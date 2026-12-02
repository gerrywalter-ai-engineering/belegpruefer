# Eval run `v2_cloud_dev40_no_retry`

- extractor: `llm`, profile: `cloud`, split: `dev`, documents: 40
- commit `8cfcfb1`, prompts `2d58ee30fad4`, options {'verifier': True, 'retry': False, 'model_risks': True, 'tau': 0.7}

| Metric | All | Invoices | Contracts |
|---|---|---|---|
| field_f1 | 0.9217 | 0.9073 | 0.9771 |
| field_precision | 0.9495 | 0.9362 | 1.0 |
| field_recall | 0.8955 | 0.8801 | 0.9552 |
| evidence_precision | 0.9863 | 0.9978 | 0.9453 |
| hallucination_rate | 0.0472 | 0.0597 | 0.0 |
| review_share | 0.0 | 0.0 | 0.0 |
| classification_accuracy | 1.0 | 1.0 | 1.0 |
| cost_usd_per_doc | 0.000567 | 0.000503 | 0.000762 |
| latency_ms_p95 | 9907 | 9000 | 10547 |
| ece | 0.0313 | 0.0383 | 0.0891 |
| error_detection_recall | | 1.0 | |
| risk_recall | | | 1.0 |
| field_f1 digital / scanned invoices | | 0.9108 / 0.8525 | |
| false alarms (errors / risks) | | 0 | 0 |

Total cost: $0.0227

## Per-field F1

| Field | F1 |
|---|---|
| auto_renewal | 1.0 |
| contract_start | 1.0 |
| currency | 0.8 |
| dpa_present | 1.0 |
| gross_total | 1.0 |
| iban | 1.0 |
| invoice_date | 1.0 |
| invoice_number | 1.0 |
| issuer_address | 0.867 |
| issuer_name | 0.633 |
| issuer_tax_number | 1.0 |
| issuer_vat_id | 1.0 |
| jurisdiction | 1.0 |
| liability_cap | 1.0 |
| line_item_net | 0.978 |
| minimum_term | 1.0 |
| net_total | 1.0 |
| notice_period | 1.0 |
| party | 0.824 |
| payment_terms | 0.967 |
| price_adjustment_clause | 1.0 |
| price_amount | 1.0 |
| price_interval | 1.0 |
| recipient_address | 0.522 |
| recipient_name | 0.536 |
| renewal_period | 1.0 |
| service_date | 1.0 |
| term | 1.0 |
| vat_amount | 1.0 |
| vat_rate | 1.0 |
