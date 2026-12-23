from app.core.redaction import MASK, Redactor


def test_known_values_are_hidden_everywhere():
    redact = Redactor(["s3cr3t-value", "multi\nline-secret-part"])
    assert redact("token=s3cr3t-value and again s3cr3t-value") == f"token={MASK} and again {MASK}"
    assert redact("line-secret-part printed alone") == f"{MASK} printed alone"
    assert redact("url-encoded: s3cr3t-value") == f"url-encoded: {MASK}"


def test_longest_secret_wins():
    redact = Redactor(["abcd1234", "abcd1234efgh"])
    assert redact("x abcd1234efgh y") == f"x {MASK} y"


def test_short_and_common_values_are_left_alone():
    redact = Redactor(["1", "true", "abc", "production"])
    assert redact("NODE_ENV=production DEBUG=true LEVEL=1 abc") == (
        f"NODE_ENV={MASK} DEBUG=true LEVEL=1 abc"
    )


def test_credential_shapes_are_hidden_without_knowing_them():
    redact = Redactor()
    cases = {
        "git clone https://user:pa55word@github.com/a/b": f"git clone https://{MASK}@github.com/a/b",
        "ghs_" + "a" * 36: MASK,
        "github_pat_" + "b" * 40: MASK,
        "npm_" + "c" * 36: MASK,
        "key AKIAABCDEFGHIJKLMNOP": f"key {MASK}",
        "Authorization: Bearer eyJhbGciOi.x.y": f"Authorization: Bearer {MASK}",
        "x-access-token:ghs_abc@github.com": f"x-access-token:{MASK}@github.com",
        "-----BEGIN RSA PRIVATE KEY-----MIIEow": MASK,
        "//registry.npmjs.org/:_authToken=abc123def": f"//registry.npmjs.org/:_authToken={MASK}",
    }
    for raw, expected in cases.items():
        assert redact(raw) == expected, raw


def test_ordinary_output_is_untouched():
    line = "dist/assets/index-DykytF2W.js   221.29 kB │ gzip: 68.88 kB"
    assert Redactor(["s3cr3t-value"])(line) == line
