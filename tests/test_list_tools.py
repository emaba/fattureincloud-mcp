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
         _patch_received(server, lambda *, type, **k: _response(ListReceivedDocumentsResponse, received.get(type, []))):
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


def _raw(payload, status=200, headers=None):
    return MagicMock(status=status, reason="", headers=headers or {}, data=json.dumps(payload).encode())


def _patch_pending(server, side_effect):
    # Patch the transport, so the real SDK method (which does not raise) runs.
    return patch.object(server.api_client, "call_api",
                        side_effect=lambda method, url, *a, **k: MagicMock(response=side_effect(url)))


def _pending(id):
    return {"id": id, "type": "agyo", "document_type": "expense", "supplier_name": "Acme",
            "date": "2026-12-24 13:13:25", "emssion_date": "2026-12-23",
            "amount_net": 100, "amount_gross": 122}


@pytest.mark.parametrize("args,channels", [({}, 3), ({"type": "agyo"}, 1)])
def test_pending_documents_accept_datetimes_and_paginate(server, args, channels):
    urls = []

    def api(url):
        urls.append(url)
        if "type=agyo" not in url:
            return _raw({"last_page": 1, "total": 0, "data": []})
        page = 2 if "&page=2" in url or "?page=2" in url else 1
        return _raw({"last_page": 2, "total": 2, "data": [_pending(page)]})
    with _patch_pending(server, api):
        result = _call(server, "list_pending_received_documents", args)
    assert len(urls) == channels + 1
    assert (result["total"], result["returned"], result["complete"]) == (2, 2, True)
    doc = result["documents"][0]
    assert (doc["date"], doc["emission_date"], doc["total"]) == ("2026-12-24", "2026-12-23", 122)


def test_pending_http_error_is_not_an_empty_list(server):
    with _patch_pending(server, lambda url: _raw({"error": {}}, status=401)):
        assert _text(server, "list_pending_received_documents", {}).startswith("Errore")


def test_pending_retries_on_rate_limit(server):
    answers = [_raw({}, 429, {"Retry-After": "3"}), _raw({"last_page": 1, "total": 0, "data": []})]
    with _patch_pending(server, lambda url: answers.pop(0)):
        assert _call(server, "list_pending_received_documents", {"type": "agyo"})["complete"] is True
    server.time.sleep.assert_called_once_with(3)


def _situation(server, **received):
    with patch.object(server.issued_api, "list_issued_documents",
                      side_effect=lambda **k: _response(ListIssuedDocumentsResponse, [])), \
         _patch_received(server, lambda *, type, **k: _response(
             ListReceivedDocumentsResponse, received.get(type, []))):
        return _call(server, "get_situation", {"year": 2026})


def _dated(doc, day):
    return {**doc, "date": day}


def test_situation_counts_self_invoices_without_vat(server):
    r = _situation(server, expense=[_received(1)],
                   self_invoice=[_received(2, "M-1", 200, 244, "Foreign Ltd", "self_invoice")])
    assert (r["costi_totali"], r["costi_imponibile"], r["margine_lordo"]) == (322, 300, -300)
    assert (r["autofatture_estere"]["conteggiate"], r["autofatture_estere"]["imponibile"]) == (1, 200)
    assert "self_invoice" in r["nota"]


@pytest.mark.parametrize("expense,counted", [
    (_dated(_received(1, "X", 20, 20, "foreign ltd"), "2026-12-10"), 0),   # close date
    (_dated(_received(1, "C-9", 20, 20, "Foreign Ltd"), "2026-03-01"), 0),  # same number
    (_dated(_received(1, "X", 20, 20, "Foreign Ltd"), "2026-06-01"), 1),    # another month
    (_dated(_received(1, "X", 21, 21, "Foreign Ltd"), "2026-12-23"), 1),    # other amount
    (_dated(_received(1, "X", 20, 20, "Other Ltd"), "2026-12-23"), 1),    # other supplier
])
def test_self_invoice_already_registered_is_not_counted_twice(server, expense, counted):
    r = _situation(server, expense=[expense],
                   self_invoice=[_received(2, "C-9", 20, 24.4, "Foreign Ltd", "self_invoice")])
    assert r["autofatture_estere"]["conteggiate"] == counted
    assert len(r["autofatture_estere"]["escluse_perche_gia_tra_le_spese"]) == 1 - counted


def test_one_expense_covers_only_one_self_invoice(server):
    r = _situation(server, expense=[_received(1, "X", 20, 20, "Foreign Ltd")],
                   self_invoice=[_received(i, f"C-{i}", 20, 24.4, "Foreign Ltd", "self_invoice") for i in (2, 3)])
    assert (r["autofatture_estere"]["conteggiate"], r["costi_imponibile"]) == (1, 40)


def test_every_runtime_tool_is_declared_in_manifest(server):
    with open("manifest.json") as f:
        declared = [t["name"] for t in json.load(f)["tools"]]
    assert sorted(declared) == sorted(t.name for t in asyncio.run(server.list_tools()))
