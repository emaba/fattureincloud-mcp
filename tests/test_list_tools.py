"""List tools and get_situation, exercised with real SDK models: plain dict
fakes hide that the SDK returns enum members and drops readOnly amounts from
to_dict().
"""

import asyncio
import importlib
import json
import sys

import pytest
from unittest.mock import MagicMock, patch

from fattureincloud_python_sdk.exceptions import ApiException
from fattureincloud_python_sdk.models.list_issued_documents_response import ListIssuedDocumentsResponse
from fattureincloud_python_sdk.models.list_pending_received_documents_response import (
    ListPendingReceivedDocumentsResponse,
)
from fattureincloud_python_sdk.models.list_received_documents_response import ListReceivedDocumentsResponse


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("FIC_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("FIC_ACCESS_TOKEN", "test_token")
    monkeypatch.setenv("FIC_COMPANY_ID", "100")
    for mod in ("server", "cache"):
        sys.modules.pop(mod, None)
    module = importlib.import_module("server")
    monkeypatch.setattr(module.time, "sleep", MagicMock())
    return module


def _response(model, rows, page=1, last_page=1, total=None):
    return model.from_dict({
        "current_page": page, "last_page": last_page,
        "total": len(rows) if total is None else total, "data": rows,
    })


def _text(server, name, args):
    return asyncio.run(server.call_tool(name, args))[0].text


def _call(server, name, args):
    return json.loads(_text(server, name, args))


def _received(id, number="1", net=100, gross=122, name="Fornitore", type="expense"):
    return {"id": id, "type": type, "date": "2026-12-23", "invoice_number": number,
            "entity": {"name": name}, "amount_net": net, "amount_vat": gross - net,
            "amount_gross": gross}


def _issued(id, type="invoice", net=100, gross=122, status="paid"):
    return {"id": id, "type": type, "number": id, "date": "2026-12-01",
            "entity": {"name": "Cliente"}, "amount_net": net, "amount_gross": gross,
            "payments_list": [{"amount": gross, "status": status, "due_date": "2026-12-31"}]}


def _patch_received(server, side_effect):
    return patch.object(server.received_api, "list_received_documents", side_effect=side_effect)


def test_received_documents_expose_number_amounts_and_envelope(server):
    rows = [_received(1, "5", 1000, 1220, "Studio Rossi"), _received(2, "9")]
    with _patch_received(server, lambda **k: _response(ListReceivedDocumentsResponse, rows)):
        result = _call(server, "list_received_documents", {"year": 2026, "month": 12})
    assert (result["total"], result["returned"], result["complete"]) == (2, 2, True)
    doc = result["documents"][0]
    assert (doc["number"], doc["amount_net"], doc["total"]) == ("5", 1000, 1220)


@pytest.mark.parametrize("query,ids", [
    ("rossi", [1]), ("FT-77", [2]), ("D'Angelo", [2]), ("nessuno", []),
])
def test_query_matches_supplier_and_number(server, query, ids):
    rows = [_received(1, "5", name="Studio Rossi"), _received(2, "FT-77", name="D'Angelo & C.")]
    with _patch_received(server, lambda **k: _response(ListReceivedDocumentsResponse, rows)):
        result = _call(server, "list_received_documents", {"year": 2026, "query": query})
    assert [d["id"] for d in result["documents"]] == ids
    assert (result["total"], result["scanned"], result["complete"]) == (len(ids), 2, True)


@pytest.mark.parametrize("given", ["credit_note", "passive_credit_note"])
def test_received_credit_note_alias(server, given):
    api = MagicMock(return_value=_response(ListReceivedDocumentsResponse, []))
    with patch.object(server.received_api, "list_received_documents", api):
        _call(server, "list_received_documents", {"year": 2026, "type": given})
    assert api.call_args.kwargs["type"] == "passive_credit_note"


def test_create_received_document_uses_alias(server):
    api = MagicMock()
    api.return_value.data.to_dict.return_value = {"id": 1, "amount_net": 1, "amount_vat": 0, "amount_gross": 1}
    with patch.object(server.received_api, "create_received_document", api):
        _call(server, "create_received_document", {"supplier_name": "X", "amount_net": 1, "type": "credit_note"})
    assert api.call_args.kwargs["create_received_document_request"]["data"]["type"] == "passive_credit_note"


def test_failing_page_never_returns_partial_list(server):
    def api(*, page, **kwargs):
        if page == 2:
            raise ApiException(status=500, reason="boom")
        return _response(ListReceivedDocumentsResponse, [_received(1)], page, 3, 3)
    with _patch_received(server, api):
        text = _text(server, "list_received_documents", {"year": 2026})
    assert text.startswith("Errore: Lettura interrotta alla pagina 2 di 3")


def test_duplicates_dropped_and_mismatch_reported(server):
    pages = {1: [_received(1), _received(2)], 2: [_received(2)]}
    with _patch_received(server, lambda *, page, **k: _response(
            ListReceivedDocumentsResponse, pages[page], page, 2, 3)):
        result = _call(server, "list_received_documents", {"year": 2026})
    assert (result["total"], result["returned"], result["complete"]) == (3, 2, False)
    assert "warning" in result


def test_rate_limit_retries_then_succeeds(server):
    ok = _response(ListReceivedDocumentsResponse, [_received(1)])
    limited = ApiException(status=429)
    limited.headers = {"Retry-After": "7"}
    with _patch_received(server, [limited, ApiException(status=429), ok]):
        assert _call(server, "list_received_documents", {"year": 2026})["returned"] == 1
    assert [c.args[0] for c in server.time.sleep.call_args_list] == [7, 2]


def test_rate_limit_gives_up_when_wait_is_too_long(server):
    limited = ApiException(status=429)
    limited.headers = {"Retry-After": "3000"}
    with _patch_received(server, limited):
        assert _text(server, "list_received_documents", {"year": 2026}).startswith("Errore")
    server.time.sleep.assert_not_called()


def test_situation_collected_outstanding_and_margin(server):
    issued = {
        "invoice": [_issued(1), _issued(2, net=200, gross=244, status="not_paid")],
        "credit_note": [_issued(3, "credit_note", 50, 61)],
    }
    received = {
        "expense": [_received(1), _received(2)],
        "passive_credit_note": [_received(3, net=10, gross=12.2, type="passive_credit_note")],
    }
    with patch.object(server.issued_api, "list_issued_documents",
                      side_effect=lambda *, type, **k: _response(ListIssuedDocumentsResponse, issued[type])), \
         _patch_received(server, lambda *, type, **k: _response(ListReceivedDocumentsResponse, received[type])):
        r = _call(server, "get_situation", {"year": 2026})
    assert (r["fatturato_lordo"], r["note_credito"], r["fatturato_netto"]) == (366, 61, 305)
    assert (r["incassato"], r["da_incassare"]) == (122, 244)
    assert (r["costi_totali"], r["note_credito_passive"]) == (231.8, 12.2)
    assert (r["ricavi_imponibile"], r["costi_imponibile"], r["margine_lordo"]) == (250, 190, 60)
    assert [p["number"] for p in r["prossime_scadenze"]] == [2]
    assert r["completo"] is True


@pytest.mark.parametrize("invoice,note,expected", [
    ("not_paid", "not_paid", 61), ("paid", "paid", 0), ("reversed", "reversed", 0),
])
def test_outstanding_accounts_for_credit_note_status(server, invoice, note, expected):
    issued = {"invoice": [_issued(1, status=invoice)],
              "credit_note": [_issued(2, "credit_note", 50, 61, status=note)]}
    with patch.object(server.issued_api, "list_issued_documents",
                      side_effect=lambda *, type, **k: _response(ListIssuedDocumentsResponse, issued[type])), \
         _patch_received(server, lambda **k: _response(ListReceivedDocumentsResponse, [])):
        assert _call(server, "get_situation", {"year": 2026})["da_incassare"] == expected


def test_pending_documents_cover_every_channel(server):
    def api(*, type, **kwargs):
        rows = [{"id": 1, "type": type, "document_type": "expense", "supplier_name": "Acme",
                 "date": "2026-12-20", "amount_net": 100, "amount_gross": 122}] if type == "agyo" else []
        return _response(ListPendingReceivedDocumentsResponse, rows)
    m = MagicMock(side_effect=api)
    with patch.object(server.received_api, "list_pending_received_documents", m):
        result = _call(server, "list_pending_received_documents", {})
    assert [c.kwargs["type"] for c in m.call_args_list] == ["agyo", "mail", "browser"]
    assert (result["returned"], result["complete"]) == (1, True)
    assert result["documents"][0]["supplier"] == "Acme"
    assert result["documents"][0]["total"] == 122


def test_every_runtime_tool_is_declared_in_manifest(server):
    with open("manifest.json") as f:
        declared = [t["name"] for t in json.load(f)["tools"]]
    assert sorted(declared) == sorted(t.name for t in asyncio.run(server.list_tools()))
