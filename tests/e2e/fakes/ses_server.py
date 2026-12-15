"""Test email sink that implements the SES SendEmail call and never delivers anything."""

from urllib.parse import parse_qs, urlsplit

from fakes.http import FakeHandler, serve

MESSAGES: list[dict[str, str]] = []

RESPONSE = (
    '<SendEmailResponse xmlns="http://ses.amazonaws.com/doc/2010-12-01/">'
    "<SendEmailResult><MessageId>{id}</MessageId></SendEmailResult>"
    "<ResponseMetadata><RequestId>{id}</RequestId></ResponseMetadata></SendEmailResponse>"
)


class SesHandler(FakeHandler):
    def do_GET(self) -> None:
        url = urlsplit(self.path)
        if url.path == "/health":
            self.send_json({"status": "ok"})
        elif url.path == "/messages":
            recipient = parse_qs(url.query)["to"][0]
            self.send_json([message for message in MESSAGES if message["to"] == recipient])
        else:
            self.send_json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        form = {key: values[0] for key, values in parse_qs(self.read_body()).items()}
        if form.get("Action") != "SendEmail":
            self.send_json({"error": f"unsupported action {form.get('Action')}"}, 400)
            return
        MESSAGES.append(
            {
                "to": form["Destination.ToAddresses.member.1"],
                "subject": form["Message.Subject.Data"],
                "text": form["Message.Body.Text.Data"],
            }
        )
        self.send_body(RESPONSE.format(id=f"e2e-{len(MESSAGES)}"), "text/xml")


if __name__ == "__main__":
    serve(SesHandler)
