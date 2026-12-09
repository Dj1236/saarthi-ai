"""extraction_schemas: seed the invoice, letter and form schemas, version 1 (M4 PR 4.1)

Revision ID: 5c1e7a9d2b40
Revises: 1affbef3300b
Create Date: 2026-12-09

docs/M4-PLAN.md §5.2. Data only: the table exists since the initial migration. Migrations
never import app code, so the definitions are literal JSON in the compact stored form;
tests/test_schemas.py asserts each one passes ``SchemaDefinition`` unchanged. Labels are
English, Hindi and Gujarati anchor phrases. Downgrade removes exactly these rows; it fails
(foreign key RESTRICT) if an extraction run already uses one, so nothing is lost silently.
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "5c1e7a9d2b40"
down_revision: str | Sequence[str] | None = "1affbef3300b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GSTIN = "^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"

SEEDS: dict[str, dict[str, Any]] = {
    "6f0c2f7e-4b7a-4c1e-9d3a-000000000001": {
        "name": "invoice",
        "version": 1,
        "document_type": "invoice",
        "description": "Tax invoice: number, date, parties, line items and total.",
        "fields": [
            {
                "name": "invoice_number",
                "type": "string",
                "required": True,
                "labels": [
                    "Invoice No",
                    "Invoice Number",
                    "बीजक संख्या",
                    "चालान संख्या",
                    "ઇન્વોઇસ નંબર",
                    "બિલ નંબર",
                ],
            },
            {
                "name": "invoice_date",
                "type": "date",
                "required": True,
                "labels": ["Invoice Date", "Date", "दिनांक", "तारीख", "તારીખ"],
            },
            {
                "name": "seller_name",
                "type": "string",
                "required": True,
                "labels": ["Seller", "Supplier", "विक्रेता", "વિક્રેતા"],
            },
            {
                "name": "seller_gstin",
                "type": "string",
                "labels": ["GSTIN", "GST No", "जीएसटीआईएन", "જીએસટીઆઈએન"],
                "pattern": GSTIN,
            },
            {
                "name": "buyer_name",
                "type": "string",
                "labels": ["Buyer", "Bill To", "Customer", "क्रेता", "ग्राहक", "ખરીદનાર", "ગ્રાહક"],
            },
            {
                "name": "line_items",
                "type": "array",
                "items": "object",
                "fields": [
                    {
                        "name": "description",
                        "type": "string",
                        "required": True,
                        "labels": ["Description", "Item", "विवरण", "वस्तु", "વર્ણન"],
                    },
                    {
                        "name": "quantity",
                        "type": "number",
                        "labels": ["Qty", "Quantity", "मात्रा", "જથ્થો"],
                    },
                    {
                        "name": "amount",
                        "type": "number",
                        "required": True,
                        "labels": ["Amount", "राशि", "રકમ"],
                    },
                ],
            },
            {
                "name": "total_amount",
                "type": "number",
                "required": True,
                "labels": ["Total", "Grand Total", "Total Amount", "कुल", "कुल राशि", "કુલ", "કુલ રકમ"],
            },
            {
                "name": "currency",
                "type": "enum",
                "labels": ["Currency", "मुद्रा", "ચલણ"],
                "values": ["INR", "USD"],
            },
        ],
    },
    "6f0c2f7e-4b7a-4c1e-9d3a-000000000002": {
        "name": "letter",
        "version": 1,
        "document_type": "letter",
        "description": "Formal letter: date, reference, sender and subject.",
        "fields": [
            {
                "name": "letter_date",
                "type": "date",
                "required": True,
                "labels": ["Date", "दिनांक", "તારીખ"],
            },
            {
                "name": "reference_number",
                "type": "string",
                "labels": ["Ref", "Ref. No", "Reference No", "पत्रांक", "संदर्भ संख्या", "સંદર્ભ નંબર"],
            },
            {
                "name": "sender_organisation",
                "type": "string",
                "labels": ["From", "प्रेषक", "મોકલનાર"],
            },
            {
                "name": "subject",
                "type": "string",
                "required": True,
                "labels": ["Subject", "विषय", "વિષય"],
            },
        ],
    },
    "6f0c2f7e-4b7a-4c1e-9d3a-000000000003": {
        "name": "form",
        "version": 1,
        "document_type": "application_form",
        "description": "Application form: applicant details and an identity document reference.",
        "fields": [
            {
                "name": "applicant_name",
                "type": "string",
                "required": True,
                "labels": ["Applicant Name", "Name", "आवेदक का नाम", "नाम", "અરજદારનું નામ", "નામ"],
            },
            {
                "name": "date_of_birth",
                "type": "date",
                "labels": ["Date of Birth", "DOB", "जन्म तिथि", "જન્મ તારીખ"],
            },
            {
                "name": "phone",
                "type": "string",
                "labels": ["Phone", "Mobile", "फोन", "मोबाइल", "ફોન", "મોબાઇલ"],
                "sensitive": True,
            },
            {
                "name": "address",
                "type": "string",
                "labels": ["Address", "पता", "સરનામું"],
            },
            {
                "name": "id_type",
                "type": "enum",
                "labels": ["ID Type", "पहचान पत्र", "ઓળખ પત્ર"],
                "values": ["aadhaar", "pan", "voter_id", "passport", "other"],
            },
            {
                "name": "id_number",
                "type": "string",
                "labels": ["ID Number", "पहचान संख्या", "ઓળખ નંબર"],
                "sensitive": True,
            },
        ],
    },
}

_table = sa.table(
    "extraction_schemas",
    sa.column("id", sa.String),
    sa.column("name", sa.String),
    sa.column("version", sa.Integer),
    sa.column("document_type", sa.String),
    sa.column("definition", sa.JSON),
    sa.column("created_at", sa.DateTime),
)


def upgrade() -> None:
    now = datetime.now(UTC).replace(tzinfo=None)  # stored naive UTC, as UTCDateTime does
    op.bulk_insert(
        _table,
        [
            {
                "id": sid,
                "name": d["name"],
                "version": d["version"],
                "document_type": d["document_type"],
                "definition": d,
                "created_at": now,
            }
            for sid, d in SEEDS.items()
        ],
    )


def downgrade() -> None:
    op.execute(_table.delete().where(_table.c.id.in_(list(SEEDS))))
