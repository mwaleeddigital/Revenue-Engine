from revenue_engine.config import Settings
from revenue_engine.dedupe import canonical_company, dedupe
from revenue_engine.enrich import MockEnricher, infer_seniority
from revenue_engine.ingest import lead_from_record, normalize_domain
from revenue_engine.models import Lead
from revenue_engine.outbound import assign_variant, two_proportion_z
from revenue_engine.routing import Router
from revenue_engine.scoring import RuleScorer


def test_normalize_domain():
    assert normalize_domain("https://www.Care-Ledger.example/pricing") == "care-ledger.example"
    assert normalize_domain("") == ""


def test_ingest_aliases_and_free_mail():
    lead = lead_from_record({"Email Address": "Ana@Gmail.com", "Job Title": "CEO", "Company Name": "X"}, "csv")
    assert lead.email == "ana@gmail.com"
    assert lead.domain == ""            # free mail never becomes a company domain
    assert lead.title == "CEO"
    work = lead_from_record({"email": "bo@clearclaims.example"}, "webhook")
    assert work.domain == "clearclaims.example"


def test_canonical_company_strips_suffixes():
    assert canonical_company("Clear Claims, Inc.") == canonical_company("CLEAR CLAIMS")


def test_dedupe_merges_and_counts():
    leads = [
        Lead(email="a@x.example", first_name="Ana", company="X Health", domain="x.example"),
        Lead(email="a@x.example", title="VP Engineering"),
        Lead(email="b@x.example", company="X HEALTH INC"),
        Lead(email="not-an-email"),
    ]
    unique, report = dedupe(leads)
    assert len(unique) == 2
    assert report.duplicates_merged == 1
    assert report.invalid_dropped == 1
    merged = next(l for l in unique if l.email == "a@x.example")
    assert merged.title == "VP Engineering" and merged.first_name == "Ana"
    # Both contacts roll up to one canonical company name.
    assert {l.company for l in unique} == {"X Health"}
    assert report.missing_fields_after < report.missing_fields_before


def test_seniority():
    assert infer_seniority("Co-Founder & CTO") == "c_suite"
    assert infer_seniority("Head of Revenue Cycle") == "vp"
    assert infer_seniority("Software Engineer") == "individual_contributor"


def test_mock_enricher_is_deterministic():
    a = MockEnricher().enrich(Lead(email="x@same.example", domain="same.example"))
    b = MockEnricher().enrich(Lead(email="y@same.example", domain="same.example"))
    assert (a.industry, a.employees, a.region) == (b.industry, b.employees, b.region)


def test_rule_scorer_explains_every_point():
    icp = Settings().icp
    lead = Lead(email="c@rcm.example", industry="revenue cycle management", employees=60,
                signals=["eligibility checks", "x12 edi"], seniority="vp")
    RuleScorer(icp).score(lead)
    assert lead.score == 30 + 20 + 15 + 12 + 8
    assert lead.tier == "A"
    assert sum(int(r.split()[0]) for r in lead.score_reasons) == lead.score


def test_off_icp_scores_low():
    lead = Lead(email="d@shop.example", industry="e-commerce", employees=25, seniority="manager")
    RuleScorer(Settings().icp).score(lead)
    assert lead.tier == "C"


def test_router_rules_and_round_robin():
    router = Router(Settings().routing)
    ent = router.route(Lead(email="e@big.example", tier="A", employees=5000, region="US-East"))
    assert ent.owner_key == "ae_ent"
    east = router.route(Lead(email="f@a.example", tier="A", employees=60, region="US-East"))
    assert east.owner_key == "ae_east"
    owners = [router.route(Lead(email=f"{i}@b.example", tier="B")).owner_key for i in range(4)]
    assert owners == ["sdr_1", "sdr_2", "sdr_1", "sdr_2"]


def test_variant_assignment_is_stable():
    assert assign_variant("same@x.example") == assign_variant("same@x.example")


def test_two_proportion_z():
    z, p = two_proportion_z(10, 100, 30, 100)
    assert z > 0 and p < 0.01
    assert two_proportion_z(0, 0, 1, 1) == (0.0, 1.0)
