# Eval run `final_cloud_test`

- extractor: `llm`, profile: `cloud`, split: `test`, documents: 61
- commit `8cfcfb1`, prompts `2d58ee30fad4`, options {'verifier': True, 'retry': True, 'model_risks': True, 'tau': 0.7}

| Metric | All | Invoices | Contracts |
|---|---|---|---|
| field_f1 | 0.9386 | 0.9282 | 0.9797 |
| field_precision | 0.963 | 0.9535 | 1.0 |
| field_recall | 0.9155 | 0.9042 | 0.9602 |
| evidence_precision | 0.9989 | 1.0 | 0.9948 |
| hallucination_rate | 0.0265 | 0.0332 | 0.0 |
| review_share | 0.0 | 0.0 | 0.0 |
| classification_accuracy | 1.0 | 1.0 | 1.0 |
| cost_usd_per_doc | 0.000681 | 0.00055 | 0.001083 |
| latency_ms_p95 | 17671 | 10047 | 20891 |
| ece | 0.0299 | 0.0149 | 0.0883 |
| error_detection_recall | | 0.9615 | |
| risk_recall | | | 1.0 |
| field_f1 digital / scanned invoices | | 0.9442 / 0.8311 | |
| false alarms (errors / risks) | | 0 | 0 |

Total cost: $0.04156

## Per-field F1

| Field | F1 |
|---|---|
| auto_renewal | 1.0 |
| contract_start | 1.0 |
| currency | 0.821 |
| dpa_present | 1.0 |
| gross_total | 1.0 |
| iban | 1.0 |
| invoice_date | 1.0 |
| invoice_number | 1.0 |
| issuer_address | 0.935 |
| issuer_name | 0.804 |
| issuer_tax_number | 1.0 |
| issuer_vat_id | 1.0 |
| jurisdiction | 1.0 |
| liability_cap | 1.0 |
| line_item_net | 0.951 |
| minimum_term | 1.0 |
| net_total | 1.0 |
| notice_period | 1.0 |
| party | 0.846 |
| payment_terms | 0.933 |
| price_adjustment_clause | 1.0 |
| price_amount | 1.0 |
| price_interval | 1.0 |
| recipient_address | 0.587 |
| recipient_name | 0.713 |
| renewal_period | 1.0 |
| service_date | 1.0 |
| term | 1.0 |
| vat_amount | 1.0 |
| vat_rate | 1.0 |
