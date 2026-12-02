from __future__ import annotations

from datetime import date
from decimal import Decimal

from belegpruefer.evals.real_invoices import amount_forms, date_forms, iban_forms, rate_forms, values_from_xml

CII = """<?xml version="1.0" encoding="UTF-8"?>
<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
  xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
  xmlns:udt="urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100">
 <rsm:ExchangedDocument><ram:ID>RE-4711</ram:ID>
  <ram:IssueDateTime><udt:DateTimeString format="102">20261115</udt:DateTimeString></ram:IssueDateTime>
 </rsm:ExchangedDocument>
 <rsm:SupplyChainTradeTransaction>
  <ram:IncludedSupplyChainTradeLineItem><ram:SpecifiedLineTradeSettlement>
   <ram:SpecifiedTradeSettlementLineMonetarySummation><ram:LineTotalAmount>100.00</ram:LineTotalAmount>
   </ram:SpecifiedTradeSettlementLineMonetarySummation></ram:SpecifiedLineTradeSettlement>
  </ram:IncludedSupplyChainTradeLineItem>
  <ram:ApplicableHeaderTradeAgreement>
   <ram:SellerTradeParty><ram:Name>Lieferant GmbH</ram:Name>
    <ram:PostalTradeAddress><ram:PostcodeCode>80333</ram:PostcodeCode><ram:LineOne>Lieferantenstr. 20</ram:LineOne>
     <ram:CityName>München</ram:CityName></ram:PostalTradeAddress>
    <ram:SpecifiedTaxRegistration><ram:ID schemeID="VA">DE123456789</ram:ID></ram:SpecifiedTaxRegistration>
   </ram:SellerTradeParty>
   <ram:BuyerTradeParty><ram:Name>Kunde AG</ram:Name></ram:BuyerTradeParty>
  </ram:ApplicableHeaderTradeAgreement>
  <ram:ApplicableHeaderTradeSettlement>
   <ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>
   <ram:ApplicableTradeTax><ram:RateApplicablePercent>19.00</ram:RateApplicablePercent></ram:ApplicableTradeTax>
   <ram:SpecifiedTradeSettlementHeaderMonetarySummation>
    <ram:TaxBasisTotalAmount>100.00</ram:TaxBasisTotalAmount><ram:TaxTotalAmount currencyID="EUR">19.00</ram:TaxTotalAmount>
    <ram:GrandTotalAmount>119.00</ram:GrandTotalAmount>
   </ram:SpecifiedTradeSettlementHeaderMonetarySummation>
  </ram:ApplicableHeaderTradeSettlement>
 </rsm:SupplyChainTradeTransaction>
</rsm:CrossIndustryInvoice>""".encode()


def test_values_from_cii_xml() -> None:
    v = values_from_xml(CII)
    assert v["invoice_number"] == "RE-4711"
    assert v["invoice_date"] == date(2026, 11, 15)
    assert v["issuer_name"] == "Lieferant GmbH" and v["recipient_name"] == "Kunde AG"
    assert v["issuer_vat_id"] == "DE123456789" and v["issuer_city"] == "München"
    # the header summation is used, not the line summation that comes first
    assert v["gross_total"] == Decimal("119.00") and v["net_total"] == Decimal("100.00")
    assert v["vat_rate"] == Decimal("19") and v["currency"] == "EUR"
    assert v["line_item_net"] == [Decimal("100.00")]


def test_search_forms() -> None:
    assert amount_forms(Decimal("1234.50")) == ["1.234,50", "1234,50", "1,234.50", "1234.50"]
    assert "15.11.2026" in date_forms(date(2026, 11, 15))
    assert iban_forms("DE89370400440532013000")[0] == "DE89 3704 0044 0532 0130 00"
    assert "19 %" in rate_forms(Decimal("19"))
