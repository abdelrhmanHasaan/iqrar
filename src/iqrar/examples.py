"""Example schemas, used by the demo server and the examples in the README.

Nothing in the library imports this module. It is here so that the browser face
and the scripts in ``examples/`` have three realistic schemas to run against,
and so that a reader can see how little it takes to describe a domain: a name,
a type, and the words that introduce the field in a sentence.

The three are deliberately from different domains, because the point of the
library is that the same pipeline fits all of them: a site supervisor's voice
note that becomes a bookkeeping entry, a clinic booking that arrives as a
WhatsApp message, and an invoice line read off a photo of a receipt.
"""

from __future__ import annotations

from .schema import Field, FieldType, Schema

BOOKKEEPING = Schema(
    name="bookkeeping_entry",
    title="قيد حساب",
    fields=(
        Field("amount", FieldType.MONEY, label="المبلغ", hints=("بمبلغ", "مبلغ", "قيمة", "حساب", "دفعت", "دفعنا")),
        Field("vendor", FieldType.TEXT, label="الجهة", hints=("من", "في", "عند", "لبائع", "بائع", "محل")),
        Field("date", FieldType.DATE, label="التاريخ", hints=("يوم", "تاريخ", "بتاريخ")),
        Field("note", FieldType.TEXT, label="ملاحظة", hints=("ملاحظة", "بخصوص"), required=False),
    ),
    default_currency="EGP",
)

CLINIC_BOOKING = Schema(
    name="clinic_booking",
    title="حجز عيادة",
    fields=(
        Field("patient", FieldType.TEXT, label="المريض", hints=("مع", "للمريض", "المريض", "اسمي", "اسمه", "باسم")),
        Field("phone", FieldType.PHONE, label="الموبايل", hints=("رقم", "موبايل", "تليفون")),
        Field("date", FieldType.DATE, label="اليوم", hints=("يوم", "تاريخ")),
        Field("time", FieldType.TIME, label="الساعة", hints=("الساعة", "الساعه")),
        Field("doctor", FieldType.TEXT, label="الدكتور", hints=("دكتور", "د.", "مع دكتور"), required=False),
    ),
    default_currency="EGP",
    default_country="EG",
)

RECEIPT_LINE = Schema(
    name="receipt_line",
    title="بند فاتورة",
    fields=(
        Field("merchant", FieldType.TEXT, label="المحل", hints=("من", "عند", "محل"), required=False),
        Field("item", FieldType.TEXT, label="الصنف", hints=("صنف", "بند", "المنتج"), required=False),
        Field("total", FieldType.MONEY, label="الإجمالي", hints=("الاجمالي", "إجمالي", "المجموع", "توتال", "الحساب")),
        Field("date", FieldType.DATE, label="التاريخ", hints=("التاريخ", "تاريخ")),
    ),
    default_currency="EGP",
)

EXAMPLES: dict[str, Schema] = {
    schema.name: schema for schema in (BOOKKEEPING, CLINIC_BOOKING, RECEIPT_LINE)
}
"""Every example schema, keyed by name."""

SAMPLES: dict[str, str] = {
    "bookkeeping_entry": "دفعت ألف وميتين جنيه في سوق الخضار امبارح، ملاحظة: خضار الأسبوع",
    "clinic_booking": "عايز أحجز مع د. سارة بكرة الساعة ٤ العصر، رقمي ٠١٠٩٣٤١١٦١١",
    "receipt_line": "سوبر ماركت النور\nالاجمالي ٢٤٧٫٥٠ جنيه\nالتاريخ ١٥/٠٣/٢٠٢٦",
}
"""A sample sentence for each example schema, used by the browser face."""
