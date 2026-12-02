# Eval run `v0_cloud_dev_no_verifier`

- extractor: `llm`, profile: `cloud`, split: `dev`, documents: 139
- commit `8cfcfb1`, prompts `2d58ee30fad4`, options {'verifier': False, 'retry': False, 'model_risks': False, 'tau': 0.7}

| Metric | All | Invoices | Contracts |
|---|---|---|---|
| field_f1 | 0.9442 | 0.9294 | 1.0 |
| field_precision | 0.964 | 0.9542 | 1.0 |
| field_recall | 0.9252 | 0.9058 | 1.0 |
| evidence_precision | 0.9895 | 0.9982 | 0.9591 |
| hallucination_rate | 0.0258 | 0.0329 | 0.0 |
| review_share | 0.0378 | 0.0482 | 0.0 |
| classification_accuracy | 1.0 | 1.0 | 1.0 |
| cost_usd_per_doc | 0.000518 | 0.000511 | 0.000537 |
| latency_ms_p95 | 9407 | 9452 | 8484 |
| ece | 0.1716 | 0.1638 | 0.2 |
| error_detection_recall | | 0.9531 | |
| risk_recall | | | 1.0 |
| field_f1 digital / scanned invoices | | 0.9394 / 0.8639 | |
| false alarms (errors / risks) | | 0 | 0 |

Total cost: $0.07199

## Per-field F1

| Field | F1 |
|---|---|
| auto_renewal | 1.0 |
| contract_start | 1.0 |
| currency | 0.876 |
| dpa_present | 1.0 |
| gross_total | 1.0 |
| iban | 1.0 |
| invoice_date | 1.0 |
| invoice_number | 1.0 |
| issuer_address | 0.913 |
| issuer_name | 0.75 |
| issuer_tax_number | 1.0 |
| issuer_vat_id | 1.0 |
| jurisdiction | 1.0 |
| liability_cap | 1.0 |
| line_item_net | 0.971 |
| minimum_term | 1.0 |
| net_total | 1.0 |
| notice_period | 1.0 |
| party | 1.0 |
| payment_terms | 0.942 |
| price_adjustment_clause | 1.0 |
| price_amount | 1.0 |
| price_interval | 1.0 |
| recipient_address | 0.623 |
| recipient_name | 0.66 |
| renewal_period | 1.0 |
| service_date | 1.0 |
| term | 1.0 |
| vat_amount | 1.0 |
| vat_rate | 1.0 |
