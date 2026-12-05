"""Reading a forwarded supplier's email."""

from __future__ import annotations

from email.message import EmailMessage

from hoard import emails


def test_an_html_email_is_read_from_its_text():
    message = EmailMessage()
    message["Subject"] = "Fwd: Shipped"
    message.set_content(
        "<div>Ours?</div><hr><p><b>From:</b> Mill &lt;Sales@Mill.test&gt;<br>"
        "<b>Subject:</b> Shipped</p><p>Order P-0007 left today.</p>",
        subtype="html",
    )

    read = emails.read(message.as_bytes())

    assert read.sender == "sales@mill.test"
    assert "order p-0007 left today." in read.words
    purchases = [emails.OpenPurchase(1, "P-0007", None), emails.OpenPurchase(2, "P-000", None)]
    assert emails.by_code(purchases, read.words) == 1
