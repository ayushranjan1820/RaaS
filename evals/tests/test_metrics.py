from raas_evals.metrics import first_relevant, mrr_at, recall_at, summarize


def test_first_relevant_is_one_based() -> None:
    assert first_relevant([False, True, True]) == 2
    assert first_relevant([False, False]) is None
    assert first_relevant([]) is None


def test_recall_and_mrr() -> None:
    ranks = [1, 3, None, 9]
    assert recall_at(ranks, 1) == 0.25
    assert recall_at(ranks, 8) == 0.5
    assert mrr_at(ranks, 8) == (1 + 1 / 3) / 4
    assert recall_at([], 8) == 0.0


def test_summarize_reports_every_cutoff() -> None:
    out = summarize([1, 2, None], ks=(1, 3))
    assert out == {"recall@1": 0.3333, "recall@3": 0.6667, "mrr@3": 0.5}
