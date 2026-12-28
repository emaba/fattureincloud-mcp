# Changelog

## v2.1.3
- FIX: `list_pending_received_documents` reported missing documents that do not exist. The API's `total` covers every channel whatever `type` is requested; the expected number now comes from `counters`, which is per channel.

## v2.1.2
- FIX: tool calls ran on the event loop, so parallel calls queued up and blocked even pings until clients gave up. Reads now run side by side (up to 4); writes still run one at a time.
- FIX: every GET is retried up to 3 times on 502, 503 and 504. Writes are not, since they may have gone through. 429 is retried for any request, unless `Retry-After` exceeds 60 seconds.
- CHANGE: `list_pending_received_documents` reports each channel separately in `channels`. When the API announces documents without sending any, the request is repeated with only the required parameters; if still empty, the API's answer is included.

## v2.1.1
- FIX: `list_pending_received_documents` failed on every document whose `date` carries a time: the API sends a datetime, the SDK model only accepts dates. The raw response is read instead, and HTTP errors are still raised.
- FIX: `get_situation` costs ignored `self_invoice` documents (foreign suppliers). They are now included for their taxable amount only (reverse-charge VAT is not paid to the supplier). Those already registered as an expense (same supplier and taxable amount, same number or dates within 31 days) are left out and listed in the new `autofatture_estere` field.
- DOCS: `list_received_documents` says that foreign invoices need `type="self_invoice"`.

## v2.1.0
- FIX: `get_situation` always reported `incassato` = 0 and no `prossime_scadenze`, because SDK enum members were compared with plain strings. `da_incassare` is now the sum of unpaid instalments, less unpaid credit notes. `get_invoice` payment statuses are now `paid` / `not_paid` instead of `PAID` / `NOT_PAID`.
- FIX: `get_situation` margin subtracted net costs from VAT-inclusive revenue. `margine_lordo` is now computed on taxable amounts (new `ricavi_imponibile`, `costi_imponibile`), `costi_totali` is VAT-inclusive like the revenue figures, and received credit notes are subtracted from costs (new `note_credito_passive`).
- FIX: `list_received_documents` returned `number: null`; it now returns the supplier's invoice number, and `total` is the gross amount (the SDK's `to_dict()` drops it). New `amount_net`, `amount_vat`. `get_received_document` returns `amount_gross` too.
- FIX: `credit_note` is accepted as an alias of `passive_credit_note` for received documents (was a 422), in both `list_received_documents` and `create_received_document`.
- CHANGE (response shape): `list_invoices`, `list_received_documents` and `list_clients` return `{total, returned, complete, documents|clients}` instead of a bare array. A failing page raises an error, never a partial list. `check_numeration` and `get_situation` report completeness too.
- CHANGE: paginated reads use a stable sort, drop duplicates, and retry on 429. `query` also matches the document number.
- NEW: `list_pending_received_documents` (read-only) lists documents in "Da registrare". Requires `fattureincloud-python-sdk>=2.1.5`.

## v2.0.1
- FIX: `list_invoices`, `list_received_documents`, `get_situation` and `list_clients` now read every result page; previously anything past the first 100 records was silently dropped (wrong totals in `get_situation`, clients not found by `list_clients`).
- FIX: the February filter on `list_invoices` and `list_received_documents` uses the real last day of the month instead of always 29.
- FIX: `mcp` dependency capped at `<2`. The server uses the 1.x `Server` API and does not start with mcp 2.x.

## v2.0.0
- FIX: `list_cost_centers` and `revenue_center` / `cost_center` validation now correctly query the right FIC API endpoint. FIC exposes cost centers and revenue centers as **two separate registries** (`/info/cost_centers` and `/info/revenue_centers`); the previous implementation only queried `/info/cost_centers`, which silently broke `revenue_center` validation on every issued document tool when the account had only revenue centers configured (the common case). Fix: two internal cached fetchers (`fetch_cost_centers`, `fetch_revenue_centers`), the `list_cost_centers` MCP tool returns their deduplicated union (matching the FIC UI "Analisi centri c/r" view), and validation on document mutations is type-specific (issued documents validate `revenue_center` against revenue_centers; received documents validate `cost_center` against cost_centers).
- NEW: MCPB bundle for Claude Desktop one-click installation. Distributable artifact `dist/fattureincloud.mcpb` produced by `scripts/build.sh`. Same 23 tools as v1.9.0, no behavioral changes for users.
- NEW: `manifest.json` (manifest_version 0.3) declaring the server entry point, runtime deps, user_config (API token + company ID + sender email), and tool annotations.
- NEW: tool annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`) on all 23 tools, both in `manifest.json` and on the `Tool()` declarations in `server.py`. Helps MCP clients reason about safe-to-replay vs side-effecting calls.
- NEW: `SECURITY.md` (vulnerability disclosure policy).
- NEW: `docs/PRIVACY.md` (Privacy Policy, mirrored at https://media-form.it/privacy-policy.html and referenced from `manifest.json`).
- NEW: `scripts/build.sh` and `scripts/validate.sh` to produce and validate the bundle.
- NEW: `.mcpbignore` to keep the bundle minimal (no tests, no dev artifacts).
- CHANGE: README extended with MCPB installation path, Privacy & Data handling, Trademark disclaimer, and Contributing sections.
- NOTE: v2.0.0 does not introduce or modify any tool. The version bump reflects the new packaging surface (MCPB) targeted at the Anthropic Software Directory.

## v1.9.0
- NEW: `list_cost_centers` — lista i centri di costo/ricavo configurati in FattureInCloud
- NEW: `get_received_document` — dettaglio fattura passiva per ID
- NEW: `create_received_document` — crea documento passivo (expense / credit_note) con fornitore, importi, categoria, descrizione, opzionale `cost_center`
- NEW: parametro opzionale `revenue_center` su `create_invoice`, `create_credit_note`, `create_proforma`, `convert_proforma_to_invoice`, `update_document`, `duplicate_invoice` (validato contro `list_cost_centers`; convert e duplicate ereditano dal documento sorgente se non passato)
- NEW: parametro opzionale `cost_center` su `create_received_document`
- NEW: cache locale file-based per fetch di anagrafica clienti e centri di costo (key per `company_id`, TTL 24h). Configurabile via `FIC_CACHE_DIR` (default `~/.fattureincloud-mcp/cache/`) e disattivabile via `FIC_CACHE_DISABLED=1`. Riduce le chiamate API ridondanti durante il flusso di creazione fatture (la stessa anagrafica veniva fetchata due volte, ora una sola)
- CHANGE: `get_invoice`, `list_invoices`, `list_received_documents` espongono `revenue_center`/`cost_center` nei risultati quando presenti
- KNOWN ISSUE: la duplicazione fatture può fallire per configurazioni cliente specifiche (workaround: duplicare manualmente dal pannello web FIC). Tracciato in `docs/KNOWN_ISSUES.md`
- NOTE: il modulo `cache.py` è collocato a top level; sarà spostato in `server/cache.py` durante un futuro refactor strutturale del modulo `server`

## v1.8.0
- NEW: `convert_proforma_to_invoice` — converte proforma in fattura elettronica (elimina proforma di default, `keep_proforma=True` per mantenerla)
- NEW: `get_pdf_url` — restituisce URL PDF e link web del documento
- NEW: `create_client` — crea nuovo cliente in anagrafica
- NEW: `update_client` — aggiorna dati cliente esistente
- FIX: `get_situation` — ora sottrae le NDC dal fatturato (fatturato_netto = fatture - NDC) e supporta filtro per cliente
- REMOVED: `mark_payment_paid` / `mark_payment_unpaid` / `list_payment_accounts` — l'API FIC richiede un conto di saldo obbligatorio non recuperabile in modo affidabile via SDK. La marcatura pagamenti va eseguita direttamente dal pannello FIC.

## v1.6.4
- FIX: `create_credit_note` — prezzi e payment positivi, FIC inverte internamente per type=credit_note
- FIX: `update_document` — stessa logica per NDC

## v1.6.3
- FIX: tentativo NDC senza payments_list (non funzionava)

## v1.6.2
- FIX: tentativo NDC con payment negativo (non funzionava)

## v1.6.1
- FIX: tentativo abs() su payment per NDC (non funzionava)

## v1.6.0
- NEW: `update_document` — modifica parziale di qualsiasi documento bozza (fattura, NDC, proforma): data, oggetto, righe, giorni pagamento. Carica l'originale e applica solo i campi passati.

## v1.5.0
- NEW: `create_credit_note` — crea nota di credito; importi positivi in input, negativi automaticamente; `source_invoice_id` opzionale
- NEW: `create_proforma` — crea proforma, non inviabile allo SDI
- CHANGE: `list_invoices` accetta parametro `type`: `invoice` (default), `credit_note`, `proforma`

## v1.4.0
- NEW: `list_invoices` accetta parametro `type`

## v1.3.0
- FIX: `create_invoice` include `ei_code` dall'anagrafica
- FIX: `duplicate_invoice` aggiorna `ei_code`
- NEW: `check_numeration`

## v1.2.0
- NEW: `delete_invoice`
- NEW: `payment_days` in `duplicate_invoice`

## v1.1.0
- Release iniziale
