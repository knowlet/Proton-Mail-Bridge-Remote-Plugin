import email
import unittest
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
from test_body_attachments import mixed_message, text_part, attached_message
import bridge_plugin as plugin
def mime(charset, payload, subtype='plain'):
    data=(f'Content-Type: text/{subtype}; charset="{charset}"\r\nContent-Transfer-Encoding: base64\r\n\r\n'.encode()+base64.b64encode(payload)+b'\r\n')
    return email.message_from_bytes(data)
class CharsetRegression(unittest.TestCase):
    def test_problematic_charset_falls_back(self):
        for charset in ('idna','undefined','fake-does-not-exist','base64','rot13'):
            for subtype in ('plain','html'):
                with self.subTest(charset=charset,subtype=subtype):
                    msg=mime(charset,b'ordinary message\xff',subtype)
                    p,h,a=plugin.upstream._extract_body(msg)
                    self.assertEqual((p,h,a),('ordinary message\ufffd','',[]) if subtype=='plain' else ('','ordinary message\ufffd',[]))
    def test_punycode_preserves_supported_codec_behavior(self):
        # Python versions differ on invalid punycode: preserve a successful
        # decode and use UTF-8 replacement only when the codec raises.
        payload = b'ordinary message\xff'
        try:
            expected = payload.decode('punycode', errors='replace')
        except UnicodeError:
            expected = payload.decode('utf-8', errors='replace')
        p, h, a = plugin.upstream._extract_body(mime('punycode', payload))
        self.assertEqual((p, h, a), (expected, '', []))

    def test_real_charsets_unchanged(self):
        for charset,string in [('utf-8','台灣'),('iso-8859-1','café'),('shift_jis','日本語'),('utf-16','測試')]:
            for subtype in ('plain','html'):
                with self.subTest(charset=charset,subtype=subtype):
                    p,h,a=plugin.upstream._extract_body(mime(charset,string.encode(charset),subtype))
                    self.assertEqual((p,h,a),(string,'',[]) if subtype=='plain' else ('',string,[]))
class ReadCharsetContract(unittest.IsolatedAsyncioTestCase):
    async def test_read_tool_keeps_other_parts(self):
        config = {"username": "owner@example.test", "imap_port": 1143,
                  "smtp_port": 1025, "cert_path": "/tmp/test-only-cert.pem",
                  "mode": "read-only"}
        read = plugin.create_server(config)._tool_manager.get_tool("proton_read_email").fn
        bad = mime("idna", "MALFORMED\u200b_PART".encode() + b"\xff")
        raw = mixed_message(text_part("FIRST_BODY"), bad, attached_message(),
                            text_part("LAST_BODY")).as_bytes()
        client = MagicMock()
        client.select.return_value = ("OK", [b"1"])
        client.uid.return_value = ("OK", [(f"1 (UID 42 BODY[] {{{len(raw)}}}".encode(), raw), b")"])
        async def call(operation):
            return operation(client)
        with patch.object(plugin.MailAccess, "prepare", new_callable=AsyncMock), \
             patch.object(plugin.upstream, "_imap_call", side_effect=call), \
             patch.object(plugin.upstream._imap_pool, "connect") as connect, \
             patch.object(plugin.subprocess, "run") as command:
            result = await read(ctx=SimpleNamespace(info=AsyncMock()), uid="42", mailbox="INBOX")
        self.assertTrue(result["ok"], result)
        data = json.dumps(result, ensure_ascii=False)
        for value in ("FIRST_BODY", "MALFORMED_PART\ufffd", "LAST_BODY", "nested.eml"):
            self.assertIn(value, data)
        self.assertNotIn("ATTACHMENT_ONLY_SENTINEL", data)
        self.assertNotIn("body_html", data)
        client.select.assert_called_once_with('"INBOX"', readonly=True)
        client.uid.assert_called_once_with("FETCH", "42", "(BODY.PEEK[])")
        connect.assert_not_called()
        command.assert_not_called()

if __name__ == "__main__":
    unittest.main(verbosity=2)
