from evaluation.metrics import compute_eval_metrics, field_match, line_item_f1


def test_field_match_money_date_text() -> None:
    assert field_match("total", "1500.004", "1500.00") is True
    assert field_match("total", "1500.02", "1500.00") is False
    assert field_match("invoice_date", "2026-03-01", "2026-03-01") is True
    assert field_match("supplier_name", "Acme, Ltd.", "ACME LTD") is True
    assert field_match("currency", None, "USD") is False
    assert field_match("currency", None, None) is True


def test_line_item_f1() -> None:
    pred = [
        {"description": "Cloud Hosting Pro", "amount": "100.00"},
        {"description": "Extra Unknown", "amount": "20.00"},
    ]
    truth = [
        {"description": "Cloud Hosting Pro Tier", "amount": "100.00"},
        {"description": "Support Fee", "amount": "50.00"},
    ]
    p, r, f1 = line_item_f1(pred, truth)
    assert p == 0.5
    assert r == 0.5
    assert f1 == 0.5


def test_compute_eval_metrics_groups_and_hallucination() -> None:
    records = [
        {
            "group": "digital_pdf",
            "status": "completed",
            "review_status": "auto_ok",
            "wall_ms": 120.0,
            "truth": {
                "invoice_number": "INV-1",
                "supplier_name": "Acme Ltd",
                "total": "110.00",
                "discount": None,
                "line_items": [{"description": "Item A", "amount": "110.00"}],
            },
            "predicted": {
                "invoice_number": "INV-1",
                "supplier_name": "Acme Ltd",
                "total": "110.00",
                "discount": "5.00",
                "line_items": [{"description": "Item A", "amount": "110.00"}],
            },
            "expected_issues": ["TOTAL_MISMATCH"],
            "predicted_issues": ["TOTAL_MISMATCH"],
        },
        {
            "group": "corrupted",
            "expect_failure": True,
            "expected_error_code": "CORRUPTED_FILE",
            "status": "failed",
            "error_code": "CORRUPTED_FILE",
            "wall_ms": 15.0,
        },
    ]
    metrics = compute_eval_metrics(records)
    ov = metrics["overall"]
    assert ov["document_success_rate"] == 1.0
    assert ov["correct_failure_rate"] == 1.0
    assert ov["fields"]["total"]["accuracy"] == 1.0
    assert ov["fields"]["discount"]["hallucination_rate"] == 1.0
    assert ov["validation_detection"]["TOTAL_MISMATCH"]["recall"] == 1.0
