import re

from pipelette.journal import Journal


def lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def test_record_writes_one_dated_line(journal_file):
    journal = Journal(journal_file)

    journal.record("sms", "backup-nas", "sent", to="…42", chars=17, parts=1)

    (line,) = lines(journal_file)
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00 sms client=backup-nas result=sent "
        r"to=…42 chars=17 parts=1",
        line,
    )


def test_lines_pile_up(journal_file):
    journal = Journal(journal_file)

    journal.record("sms", "one", "sent")
    journal.record("sms", "two", "failed", reason="The modem does not answer.")

    first, second = lines(journal_file)
    assert "client=one" in first
    assert 'reason="The modem does not answer."' in second


def test_values_with_spaces_or_quotes_stay_on_one_line(journal_file):
    journal = Journal(journal_file)

    journal.record("sms", "one", "failed", reason='said "no"\nthen left')

    (line,) = lines(journal_file)
    assert line.endswith('reason="said \\"no\\" then left"')


def test_journal_follows_a_file_replaced_by_logrotate(journal_file):
    journal = Journal(journal_file)
    journal.record("sms", "one", "sent")

    rotated = journal_file.with_suffix(".log.1")
    journal_file.rename(rotated)
    journal.record("sms", "two", "sent")

    assert "client=one" in lines(rotated)[0]
    assert len(lines(rotated)) == 1
    assert "client=two" in lines(journal_file)[0]


def test_journal_without_file_only_logs(journal_file):
    journal = Journal(None)

    journal.record("sms", "one", "sent")

    assert journal.writes_to_file is False
    assert not journal_file.exists()


def test_journal_in_a_missing_folder_does_not_stop_the_service(tmp_path):
    journal = Journal(tmp_path / "missing" / "pipelette.log")

    journal.record("sms", "one", "sent")

    assert journal.writes_to_file is False
