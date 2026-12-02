# Eval run `v3_cloud_dev_seller_check`

- extractor: `llm`, profile: `cloud`, split: `dev`, documents: 139
- commit `1bacea5`, prompts `2d58ee30fad4`, options {'verifier': True, 'retry': True, 'model_risks': True, 'seller_check': True, 'tau': 0.7}

| Metric | All | Invoices | Contracts |
|---|---|---|---|
| field_f1 | 0.9587 | 0.9519 | 0.9847 |
| field_precision | 0.9828 | 0.9782 | 1.0 |
| field_recall | 0.9358 | 0.927 | 0.9698 |
| evidence_precision | 0.9896 | 0.9982 | 0.9578 |
| hallucination_rate | 0.0102 | 0.0129 | 0.0 |
| review_share | 0.0 | 0.0 | 0.0 |
| classification_accuracy | 1.0 | 1.0 | 1.0 |
| cost_usd_per_doc | 0.000652 | 0.00053 | 0.001016 |
| latency_ms_p95 | 18625 | 10952 | 20766 |
| ece | 0.0501 | 0.0413 | 0.0833 |
| error_detection_recall | | 0.9688 | |
| risk_recall | | | 1.0 |
| field_f1 digital / scanned invoices | | 0.9611 / 0.8918 | |
| false alarms (errors / risks) | | 0 | 2 |

Total cost: $0.09065

## Per-field F1

| Field | F1 |
|---|---|
| auto_renewal | 1.0 |
| contract_start | 1.0 |
| currency | 0.844 |
| dpa_present | 1.0 |
| gross_total | 1.0 |
| iban | 1.0 |
| invoice_date | 1.0 |
| invoice_number | 1.0 |
| issuer_address | 0.906 |
| issuer_name | 0.99 |
| issuer_tax_number | 1.0 |
| issuer_vat_id | 1.0 |
| jurisdiction | 1.0 |
| liability_cap | 1.0 |
| line_item_net | 0.971 |
| minimum_term | 1.0 |
| net_total | 0.995 |
| notice_period | 1.0 |
| party | 0.889 |
| payment_terms | 0.937 |
| price_adjustment_clause | 1.0 |
| price_amount | 1.0 |
| price_interval | 1.0 |
| recipient_address | 0.57 |
| recipient_name | 0.913 |
| renewal_period | 1.0 |
| service_date | 1.0 |
| term | 1.0 |
| vat_amount | 1.0 |
| vat_rate | 1.0 |
