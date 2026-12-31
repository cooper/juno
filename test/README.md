# Tests

Integration tests: real juno servers are started on free local ports, and the tests
talk to them as IRC clients and as fake linked servers.

    test/run.sh                          # everything
    test/run.sh cap monitor              # only cases/cap.py and cases/monitor.py
    test/run.sh cap_req_case_sensitive   # one test, by name
    python3 test/run.py --list           # every file and the tests in it

They need perl with juno's dependencies (`local/` is used if it's there) and python3.

## Layout

    run.sh          starts the servers, then runs run.py
    run.py          finds every file in cases/ and runs it
    cases/          the tests, one file per subject
    lib/harness.py  what every test uses: the client, the fake servers, @test
    lib/common.py   helpers that more than one case file uses
    lib/accounts.py the fixture for built-in accounts (fake LDAP, tokens, hook)

`run.py` finds the case files by itself. There is no list of files or of tests to add
a line to.

## Adding tests

**A new feature gets a new file** in `cases/`, named for the feature
(`cases/chathistory.py`). Two people working on two features then never touch the
same file.

A fix to something that already has a file goes in that file.

A case file looks like this:

    # What the file covers, in a line.
    from lib.harness import *

    @test
    def away_notify_reaches_shared_channels():
        a, b = client('a', caps=['away-notify']), client('b')
        join('#' + nick('chan'), a, b)
        b.send('AWAY :gone')
        assert a.wait(' AWAY '), 'no AWAY for the other member'

- Test names are unique across all files, since a test can be run by name.
- A helper that one file needs stays in that file. Move it to `lib/common.py` only
  when a second file needs it. Don't add to `lib/harness.py` for one feature.
- Tests for built-in accounts also start with `from lib.accounts import *`.
- A test that can't run here (no TLS, no c.test) raises `Skip('why')`.
- A file that restarts or reloads a server sets `LAST = True`, so it runs after the
  others. Tests must not otherwise depend on the order of the files.

## The servers

| server | linked to | for |
|---|---|---|
| a.test | b.test (JELP) | most tests; the fake JELP and TS6 servers link here |
| b.test | a.test | the far side of anything relayed |
| c.test | e.test | built-in accounts with an identity provider (fake LDAP and tokens) |
| d.test | nothing | built-in accounts with local passwords and a registration hook |
| e.test | c.test | accounts synced between two servers |

Every server also has connect blocks for relay1.test and relay2.test, fake JELP
servers whose links allow account data over plaintext, for tests of relaying
(`cases/jelp_relay.py`). The a.test–b.test link allows it too, since neither runs
Account.

Their configuration is written by `run.sh`. A new server option that a test needs is
added there.
