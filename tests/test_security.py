from app.security.hmac_verify import sign_payload, verify_signature
from app.security.idempotency import idempotency_store
from app.security.pii import PIITokenizer, detokenize_for_session, tokenize_for_session

# --- HMAC ---------------------------------------------------------------


def test_valid_signature_verifies() -> None:
    body = b'{"resolver_role": "admin"}'
    signature = sign_payload(body)
    assert verify_signature(body, signature) is True


def test_tampered_body_fails_verification() -> None:
    body = b'{"resolver_role": "admin"}'
    signature = sign_payload(body)
    tampered_body = b'{"resolver_role": "read_only"}'
    assert verify_signature(tampered_body, signature) is False


def test_wrong_signature_fails_verification() -> None:
    body = b'{"resolver_role": "admin"}'
    assert verify_signature(body, "0" * 64) is False


# --- Idempotency ----------------------------------------------------------


def test_first_acquire_succeeds() -> None:
    assert idempotency_store.acquire("test:key:1", ttl_seconds=60) is True


def test_second_acquire_of_same_key_is_blocked() -> None:
    key = "test:key:2"
    first = idempotency_store.acquire(key, ttl_seconds=60)
    second = idempotency_store.acquire(key, ttl_seconds=60)
    assert first is True
    assert second is False


def test_different_keys_do_not_block_each_other() -> None:
    assert idempotency_store.acquire("test:key:3a", ttl_seconds=60) is True
    assert idempotency_store.acquire("test:key:3b", ttl_seconds=60) is True


# --- PII tokenization -----------------------------------------------------


def test_email_is_tokenized() -> None:
    tokenizer = PIITokenizer()
    result = tokenizer.tokenize_text("Contact john.smith@example.com for details")
    assert "john.smith@example.com" not in result
    assert "[EMAIL_1]" in result


def test_phone_is_tokenized() -> None:
    tokenizer = PIITokenizer()
    result = tokenizer.tokenize_text("Call +1 555-123-4567 to confirm")
    assert "555-123-4567" not in result
    assert "[PHONE_1]" in result


def test_name_is_tokenized() -> None:
    tokenizer = PIITokenizer()
    result = tokenizer.tokenize_text("John Smith requested a refund")
    assert "John Smith" not in result
    assert "[NAME_1]" in result


def test_same_value_reuses_same_token() -> None:
    tokenizer = PIITokenizer()
    first = tokenizer.tokenize_text("Email is john.smith@example.com")
    second = tokenizer.tokenize_text("Confirmed: john.smith@example.com")
    assert "[EMAIL_1]" in first
    assert "[EMAIL_1]" in second
    assert "[EMAIL_2]" not in second


def test_detokenize_restores_original_value() -> None:
    tokenizer = PIITokenizer()
    tokenized = tokenizer.tokenize_text("John Smith's email is john.smith@example.com")
    restored = tokenizer.detokenize_text(tokenized)
    assert restored == "John Smith's email is john.smith@example.com"


def test_tokenize_dict_masks_nested_pii() -> None:
    tokenizer = PIITokenizer()
    data = {
        "subscription": {
            "customer_name": "John Smith",
            "customer_email": "john.smith@example.com",
            "status": "CANCELLED",
        }
    }
    result = tokenizer.tokenize(data)
    assert result["subscription"]["customer_name"] == "[NAME_1]"
    assert result["subscription"]["customer_email"] == "[EMAIL_1]"
    # Non-PII fields pass through untouched.
    assert result["subscription"]["status"] == "CANCELLED"


def test_iso_timestamp_is_not_mistaken_for_a_phone_number() -> None:
    """Regression test for a real false positive caught during live Phase 5
    testing: the phone regex matched the date portion of an ISO 8601
    timestamp (e.g. "2026-08-09T08:25:15Z" -> "2026-08-09" looked
    phone-shaped). Structured timestamp fields should pass through
    untouched rather than being scanned as free text."""
    tokenizer = PIITokenizer()
    data = {"updated_at": "2026-08-09T08:25:15.510198Z"}
    result = tokenizer.tokenize(data)
    assert result["updated_at"] == "2026-08-09T08:25:15.510198Z"


def test_session_tokenizer_is_reused_across_calls() -> None:
    session_id = "test-session-1"
    tokenize_for_session(session_id, {"note": "Case opened for John Smith"})
    result = tokenize_for_session(session_id, {"note": "Refund approved for John Smith"})
    assert result["note"] == "Refund approved for [NAME_1]"


def test_detokenize_for_session_restores_value() -> None:
    session_id = "test-session-2"
    tokenized = tokenize_for_session(session_id, {"note": "Refund for John Smith"})
    restored = detokenize_for_session(session_id, tokenized["note"])
    assert restored == "Refund for John Smith"
