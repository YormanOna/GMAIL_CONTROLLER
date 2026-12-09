"""Prueba 33 (Fase 6.2): Cliente Gmail paginado, history.list, expiracion 404 y backoff sin red."""

from pathlib import Path
import sys
import unittest

from googleapiclient.errors import HttpError
import httplib2

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from services.gmail_service import (
    GmailHistoryDelta,
    GmailMessagePage,
    GmailRateLimitError,
    GmailService,
    GmailTransientError,
)


def _make_http_error(status: int, reason: str = "error", body: bytes = b"{}") -> HttpError:
    resp = httplib2.Response({"status": str(status), "reason": reason})
    return HttpError(resp, body)


class _FakeRequest:
    def __init__(self, handler) -> None:
        self._handler = handler

    def execute(self):
        return self._handler()


class _FakeMessagesResource:
    def __init__(self, pages: dict[tuple[str | None, str | None], dict], raw_items: dict[str, list]) -> None:
        self.pages = pages
        self.raw_items = raw_items
        self.list_calls: list[dict] = []
        self.get_calls: list[dict] = []

    def list(self, **params):
        self.list_calls.append(dict(params))
        key = (params.get("pageToken"), params.get("q"))
        return _FakeRequest(lambda: self.pages.get(key, {"messages": []}))

    def get(self, **params):
        self.get_calls.append(dict(params))
        mid = params["id"]

        def _run():
            action = self.raw_items[mid].pop(0)
            if isinstance(action, Exception):
                raise action
            return action

        return _FakeRequest(_run)


class _FakeHistoryResource:
    def __init__(self, responses: dict[tuple[str, str | None], object]) -> None:
        self.responses = responses
        self.calls: list[dict] = []

    def list(self, **params):
        self.calls.append(dict(params))
        key = (params["startHistoryId"], params.get("pageToken"))

        def _run():
            outcome = self.responses[key]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

        return _FakeRequest(_run)


class _FakeLabelsResource:
    def __init__(self, labels: dict[str, object]) -> None:
        self.labels = labels

    def get(self, **params):
        lid = params["id"]

        def _run():
            val = self.labels[lid]
            if isinstance(val, Exception):
                raise val
            return val

        return _FakeRequest(_run)


class _FakeUsersResource:
    def __init__(self, messages_res, history_res, labels_res) -> None:
        self._messages = messages_res
        self._history = history_res
        self._labels = labels_res

    def messages(self):
        return self._messages

    def history(self):
        return self._history

    def labels(self):
        return self._labels


class _FakeGmailAPI:
    def __init__(self, messages_res=None, history_res=None, labels_res=None) -> None:
        self._users = _FakeUsersResource(messages_res, history_res, labels_res)

    def users(self):
        return self._users


class Subphase62GmailSyncClientTests(unittest.TestCase):
    """Pruebas unitarias de GmailService extendido usando cliente API simulado."""

    def test_list_messages_page_query_and_repeated_token_guard(self) -> None:
        pages = {
            (None, "before:1764000000"): {
                "messages": [{"id": "m1", "threadId": "t1"}, {"id": "m2", "threadId": "t2"}],
                "nextPageToken": "tok_2",
                "resultSizeEstimate": 5,
            },
            ("tok_2", "before:1764000000"): {
                "messages": [{"id": "m3", "threadId": "t3"}],
                "nextPageToken": "tok_2",  # token repetido -> debe detenerse sin loop infinito
                "resultSizeEstimate": 5,
            },
        }
        msg_res = _FakeMessagesResource(pages=pages, raw_items={})
        gmail = GmailService()
        gmail.service = _FakeGmailAPI(messages_res=msg_res)

        page1 = gmail.list_messages_page(
            "Label_1",
            max_results=2,
            query="before:1764000000",
        )
        self.assertIsInstance(page1, GmailMessagePage)
        self.assertEqual([m["id"] for m in page1.messages], ["m1", "m2"])
        self.assertEqual(page1.next_page_token, "tok_2")
        self.assertEqual(page1.result_size_estimate, 5)

        listed = gmail.list_messages_by_label(
            "Label_1",
            max_results=10,
            query="before:1764000000",
        )
        self.assertEqual([m["id"] for m in listed], ["m1", "m2", "m3"])

    def test_list_history_handles_added_labeled_pagination_and_404_expired(self) -> None:
        history_res = _FakeHistoryResource(
            {
                ("100", None): {
                    "historyId": "150",
                    "nextPageToken": "hp_2",
                    "history": [
                        {
                            "id": "101",
                            "messagesAdded": [
                                {"message": {"id": "m_new_1", "labelIds": ["Label_Bank"]}},
                                {"message": {"id": "m_other", "labelIds": ["Label_Other"]}},
                            ],
                        },
                        {
                            "id": "102",
                            "labelsAdded": [
                                {"message": {"id": "m_old_labeled"}, "labelIds": ["Label_Bank"]},
                                {"message": {"id": "m_wrong_lbl"}, "labelIds": ["Label_Other"]},
                            ],
                        },
                    ],
                },
                ("100", "hp_2"): {
                    "historyId": "180",
                    "history": [
                        {
                            "id": "103",
                            "messagesAdded": [
                                {"message": {"id": "m_new_1", "labelIds": ["Label_Bank"]}},  # duplicado
                                {"message": {"id": "m_new_2"}},  # sin labelIds en respuesta parcial
                            ],
                        }
                    ],
                },
                ("50", None): _make_http_error(404, "Requested entity was not found."),
            }
        )
        gmail = GmailService()
        gmail.service = _FakeGmailAPI(history_res=history_res)

        delta = gmail.list_history("100", label_id="Label_Bank")
        self.assertIsInstance(delta, GmailHistoryDelta)
        self.assertFalse(delta.history_expired)
        self.assertEqual(delta.latest_history_id, "180")
        self.assertEqual(delta.pages_fetched, 2)
        self.assertEqual(delta.added_message_ids, ("m_new_1", "m_old_labeled", "m_new_2"))

        expired = gmail.list_history("50", label_id="Label_Bank")
        self.assertTrue(expired.history_expired)
        self.assertIsNone(expired.latest_history_id)
        self.assertEqual(expired.added_message_ids, ())

    def test_transient_429_retries_with_backoff_and_raises_when_exhausted(self) -> None:
        sleeps: list[float] = []
        raw_items = {
            "m_ok": [
                _make_http_error(429, "Rate Limit Exceeded"),
                _make_http_error(503, "Backend Error"),
                {
                    "id": "m_ok",
                    "threadId": "t1",
                    "labelIds": ["Label_Bank"],
                    "snippet": "Transferencia",
                    "historyId": "222",
                    "internalDate": "1765000000000",
                    "sizeEstimate": 1000,
                    "raw": "aGVsbG8=",
                },
            ],
            "m_exhaust": [
                _make_http_error(429, "Rate Limit Exceeded"),
                _make_http_error(429, "Rate Limit Exceeded"),
                _make_http_error(429, "Rate Limit Exceeded"),
            ],
            "m_forbidden": [
                _make_http_error(403, "Forbidden"),
            ],
        }
        msg_res = _FakeMessagesResource(pages={}, raw_items=raw_items)
        gmail = GmailService(
            max_retries=2,
            retry_base_seconds=0.5,
            sleep_fn=sleeps.append,
        )
        gmail.service = _FakeGmailAPI(messages_res=msg_res)

        fetched = gmail.get_message_raw("m_ok")
        self.assertEqual(fetched["id"], "m_ok")
        self.assertEqual(fetched["historyId"], "222")
        self.assertEqual(len(sleeps), 2)
        self.assertGreaterEqual(sleeps[0], 0.5)
        self.assertGreaterEqual(sleeps[1], 1.0)

        sleeps.clear()
        with self.assertRaises(GmailTransientError):
            gmail.get_message_raw("m_exhaust")
        self.assertEqual(len(sleeps), 2)

        sleeps.clear()
        with self.assertRaises(HttpError):
            gmail.get_message_raw("m_forbidden")
        self.assertEqual(len(sleeps), 0)

    def test_get_label_detail_or_none_handles_deleted_label(self) -> None:
        labels_res = _FakeLabelsResource(
            {
                "Label_OK": {
                    "id": "Label_OK",
                    "name": "PICHINCHA RENOMBRADA",
                    "type": "user",
                    "messagesTotal": 120,
                    "messagesUnread": 3,
                    "threadsTotal": 110,
                    "threadsUnread": 2,
                },
                "Label_Gone": _make_http_error(404, "Not Found"),
            }
        )
        gmail = GmailService()
        gmail.service = _FakeGmailAPI(labels_res=labels_res)

        ok_info = gmail.get_label_detail_or_none("Label_OK")
        self.assertIsNotNone(ok_info)
        self.assertEqual(ok_info["name"], "PICHINCHA RENOMBRADA")
        self.assertEqual(ok_info["messages_total"], 120)

        self.assertIsNone(gmail.get_label_detail_or_none("Label_Gone"))

    def test_http_403_quota_exceeded_retries_and_raises_rate_limit_and_chunks_batch(self) -> None:
        sleeps: list[float] = []
        quota_err = _make_http_error(
            403,
            "Quota exceeded",
            b'{"error":{"message":"Quota exceeded for quota metric \'Total Query Cost\' and limit \'Units per minute per user\'"}}',
        )
        msg_res = _FakeMessagesResource(
            pages={},
            raw_items={"m_quota": [quota_err, quota_err, quota_err]},
        )
        gmail = GmailService(max_retries=2, retry_base_seconds=0.5, sleep_fn=sleeps.append)
        gmail.service = _FakeGmailAPI(messages_res=msg_res)

        with self.assertRaises(GmailRateLimitError):
            gmail.get_message_raw("m_quota")
        self.assertEqual(len(sleeps), 2)
        self.assertGreaterEqual(sleeps[0], 2.0)

        # Verificar que get_messages_raw_batch divide en sub-lotes de <= 10 peticiones
        chunk_sizes: list[int] = []

        class _FakeBatch:
            def __init__(self) -> None:
                self._items = []

            def add(self, req, callback=None, request_id=None):
                self._items.append((req, callback, request_id))

            def execute(self):
                chunk_sizes.append(len(self._items))
                for _req, cb, rid in self._items:
                    cb(rid, {"id": rid, "threadId": "t1", "raw": "abc"}, None)

        class _FakeBatchAPI(_FakeGmailAPI):
            def new_batch_http_request(self):
                return _FakeBatch()

        sleeps.clear()
        batch_msg_res = _FakeMessagesResource(pages={}, raw_items={})
        gmail_batch = GmailService(max_retries=1, retry_base_seconds=0.5, sleep_fn=sleeps.append)
        gmail_batch.service = _FakeBatchAPI(messages_res=batch_msg_res)

        out = gmail_batch.get_messages_raw_batch([f"id_{i}" for i in range(25)])
        self.assertEqual(len(out), 25)
        self.assertEqual(chunk_sizes, [10, 10, 5])
        self.assertEqual(len(sleeps), 2)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 6.2 - CLIENTE GMAIL PAGINADO, HISTORY Y BACKOFF")
    print("=" * 76)
    unittest.main(verbosity=2)
