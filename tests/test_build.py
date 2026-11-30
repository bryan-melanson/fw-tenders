"""Offline tests: run with `python -m unittest discover tests`.

The fixture CSV uses the column names from the CanadaBuys data dictionary,
with made-up rows.
"""
import csv
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import build  # noqa: E402

HEADERS = [
    "title-titre-eng", "title-titre-fra", "referenceNumber-numeroReference", "amendmentNumber-numeroModification",
    "solicitationNumber-numeroSollicitation", "publicationDate-datePublication", "tenderClosingDate-appelOffresDateCloture",
    "amendmentDate-dateModification", "expectedContractStartDate-dateDebutContratPrevue",
    "expectedContractEndDate-dateFinContratPrevue", "tenderStatus-appelOffresStatut-eng", "gsin-nibs",
    "gsinDescription-nibsDescription-eng", "unspsc", "unspscDescription-eng", "procurementCategory-categorieApprovisionnement",
    "noticeType-avisType-eng", "procurementMethod-methodeApprovisionnement-eng", "selectionCriteria-criteresSelection-eng",
    "limitedTenderingReason-raisonAppelOffresLimite-eng", "tradeAgreements-accordsCommerciaux-eng",
    "regionsOfOpportunity-regionAppelOffres-eng", "regionsOfDelivery-regionsLivraison-eng",
    "contractingEntityName-nomEntitContractante-eng", "endUserEntitiesName-nomEntitesUtilisateurFinal-eng",
    "contactInfoName-informationsContactNom", "contactInfoEmail-informationsContactCourriel",
    "contactInfoPhone-contactInfoTelephone", "noticeURL-URLavis-eng", "attachment-piecesJointes-eng",
    "tenderDescription-descriptionAppelOffres-eng", "tenderDescription-descriptionAppelOffres-fra",
]


def row(**kw):
    base = {h: "" for h in HEADERS}
    m = {
        "title": "title-titre-eng", "title_fr": "title-titre-fra", "ref": "referenceNumber-numeroReference",
        "sol": "solicitationNumber-numeroSollicitation", "pub": "publicationDate-datePublication",
        "closes": "tenderClosingDate-appelOffresDateCloture", "status": "tenderStatus-appelOffresStatut-eng",
        "desc": "tenderDescription-descriptionAppelOffres-eng", "desc_fr": "tenderDescription-descriptionAppelOffres-fra",
        "unspsc": "unspsc", "entity": "contractingEntityName-nomEntitContractante-eng",
        "end_user": "endUserEntitiesName-nomEntitesUtilisateurFinal-eng",
        "regions": "regionsOfDelivery-regionsLivraison-eng", "method": "procurementMethod-methodeApprovisionnement-eng",
        "url": "noticeURL-URLavis-eng", "att": "attachment-piecesJointes-eng",
        "trade": "tradeAgreements-accordsCommerciaux-eng",
    }
    for k, v in kw.items():
        base[m[k]] = v
    return base


ROWS = [
    row(title="Firmware development for sensor nodes", ref="TEST-001", sol="W0001-26-0001", pub="2026-11-18",
        closes="2026-11-24T14:00:00", status="Open", entity="Department of National Defence",
        desc="<p>The contractor will develop low-power firmware for ARM Cortex-M sensor boards.</p><p>Includes a secure bootloader.</p>",
        regions="*National Capital Region (NCR)\n", method="Competitive – Open Bidding",
        url="https://example.org/notice/1", att="https://example.org/sow.pdf\nhttps://example.org/criteria.pdf",
        trade="*Canadian Free Trade Agreement (CFTA)\n*World Trade Organization-Agreement on Government Procurement (WTO-GPA)"),
    row(title="Développement de micrologiciel", title_fr="Développement de micrologiciel", ref="TEST-002",
        closes="2026-12-10 14:00", status="Open", entity="Agence spatiale canadienne",
        desc_fr="Micrologiciel pour systèmes embarqués."),
    row(title="Removal of PCB-contaminated transformers", ref="TEST-003", closes="2026-12-01", status="Open",
        desc="Disposal of polychlorinated biphenyls."),
    row(title="Office furniture", ref="TEST-004", closes="2026-12-01", status="Open",
        desc="Desks with embedded cable trays."),
    row(title="Embedded software support", ref="TEST-005", closes="2026-11-01", status="Open",
        desc="Already closed."),
    row(title="RFSA for Riding Mowers", title_fr="Tondeuse à conducteur embarqué", ref="TEST-007",
        closes="2027-01-31", status="Open", desc="Riding mowers for grounds maintenance."),
    row(title="Sensor maintenance services", ref="TEST-008", closes="2026-12-15", status="Open",
        desc="Includes updating firmware on existing units."),
    row(title="Software licence renewal", ref="TEST-009", closes="2026-12-15", status="Open",
        desc="Renewal of software subscriptions."),
    row(title="Custom software development for case tracking", ref="TEST-012", closes="2026-12-15", status="Open",
        desc="Agile team to build a web application."),
    row(title="RTOS port", ref="TEST-006", closes="2026-12-20", status="Cancelled"),
]


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.csv = self.tmp / "open.csv"
        with open(self.csv, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=HEADERS)
            w.writeheader()
            w.writerows(ROWS)
        self.cfg = build.load_config(ROOT / "config.toml")
        self.now = datetime(2026, 11, 20, 20, 0, tzinfo=timezone.utc)
        self.out = self.tmp / "site"
        self.matches = build.build(self.csv, None, self.cfg, self.out, self.tmp / "seen.json", now=self.now)
        self.by_ref = {t.ref: t for t in self.matches}

    def test_selects_right_tenders(self):
        self.assertEqual(set(self.by_ref), {"TEST-001", "TEST-002", "TEST-008", "TEST-012"})

    def test_hits_and_french(self):
        self.assertEqual(self.by_ref["TEST-001"].hits[:2], ["firmware", "Cortex-M"])
        self.assertIn("firmware", self.by_ref["TEST-002"].hits)
        self.assertIn("embedded", self.by_ref["TEST-002"].hits)

    def test_parsing(self):
        t = self.by_ref["TEST-001"]
        self.assertEqual(t.closes, "2026-11-24T14:00:00-05:00")
        self.assertEqual(len(t.attachments), 2)
        self.assertTrue(t.summary.startswith("The contractor will develop"))
        self.assertNotIn("<p>", t.description)

    def test_outputs(self):
        self.assertTrue((self.out / "index.html").exists())
        self.assertTrue((self.out / "t" / "test-001.html").exists())
        self.assertTrue((self.out / "t" / "test-001.ics").exists())
        data = json.loads((self.out / "data.json").read_text())
        self.assertEqual(data["count"], 4)
        self.assertTrue(self.by_ref["TEST-001"].is_new)


if __name__ == "__main__":
    unittest.main()
