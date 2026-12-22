from claims.activities import compute_payout, format_reference


def test_format_reference():
    assert format_reference("c1") == "REF-C1"


def test_payout_without_deductible():
    assert compute_payout(50.5, 0) == 50.5
