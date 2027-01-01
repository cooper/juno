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
    conf/           what one feature's tests need from the servers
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
- A module, option or port that the tests need from the servers goes in a file in
  `conf/`, not in `run.sh` (see [below](#what-a-feature-needs-from-the-servers)).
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

`run.sh` writes their configuration.

## What a feature needs from the servers

A feature whose tests need something from the servers (a module loaded, an option
set, a port of its own) says so in a file of its own, `conf/<feature>.sh`, next to
its `cases/<feature>.py`. `run.sh` runs every file in `conf/` before it starts the
servers. As with the case files, there is no list to add one to, so two features
never change the same lines.

    # conf/redact.sh
    modules all Redact
    conf all "[ redact ]
        window = 4"

    # a port of its own, and something only for TLS
    ports A_EXAMPLE A_EXAMPLE_TLS
    listen a "exampleport = [ $A_EXAMPLE ]"
    if have_tls; then
        listen a "examplesslport = [ $A_EXAMPLE_TLS ]"
    fi
    export JUNO_TEST_A_EXAMPLE="$A_EXAMPLE"

| | |
|---|---|
| `ports NAME...` | free local ports, in shell variables with these names |
| `modules SERVER NAME...` | load modules |
| `listen SERVER OPTION` | an option for the server's `[ listen ]` block |
| `link SERVER OPTION` | an option for its `[ connect ]` block to the server it's linked to |
| `conf SERVER TEXT` | more configuration, at the end of its file |
| `have_tls` | true if the servers have TLS ports |

`SERVER` is `a` to `e`, or `all`. What a test needs to know, such as a port, is
exported as `JUNO_TEST_...`, and the case file reads it with `os.environ.get`. Say
what the file sets up in a comment at its top; this page doesn't list them.

Change `run.sh` itself only for what every test depends on.
