# CONFSET keeps the configuration file in step with the database.
from lib.harness import *
from lib.common import *

# the lines of a file that aren't blank, without trailing whitespace
def conf_lines(text):
    return [l.rstrip() for l in text.split('\n') if l.strip()]

@test
def confset_writes_config_file():
    if not A_CONF:
        raise Skip('JUNO_TEST_LOG not set')
    before = conf_lines(a_conf())
    o = oper('cs')

    # the value can't run code or start a comment when the file is parsed
    o.send('CONFSET a.test users/confset_test :"hi #x $ENV{HOME} @{[ die ]}"')
    l = wait_for(o, lambda l: 'Set [ users ] confset_test' in l)
    assert l, 'no reply to CONFSET'
    assert '(saved to ircd.conf)' in l, f'not saved: {l}'
    after = conf_lines(a_conf())
    new = [x for x in after if 'confset_test' in x]
    assert len(new) == 1 and new[0].split() == [
        'confset_test', '=', r'"hi', r'\x{23}x', r'\x{24}ENV{HOME}',
        r'\x{40}{[', 'die', ']}"'], f'written as {new}'

    # it went at the end of [ users ], and nothing else changed
    i = after.index(new[0])
    assert after[:i] + after[i + 1:] == before, 'other lines changed'
    assert after[i - 1].lstrip().startswith('client_tag_deny'), \
        f'not at the end of [ users ]: {after[i - 1]}'

    # CONFDEL takes it back out
    o.send('CONFDEL a.test users/confset_test')
    l = wait_for(o, lambda l: 'Set [ users ] confset_test' in l)
    assert l and '(saved to ircd.conf)' in l, f'not removed: {l}'
    assert conf_lines(a_conf()) == before, 'file differs after CONFDEL'

@test
def confset_writes_only_where_the_file_says():
    if not A_CONF:
        raise Skip('JUNO_TEST_LOG not set')
    before = a_conf()
    o = oper('cs')

    # b.test has no [ confset ] write_file, and turning it on from IRC
    # only reaches the database, so it still isn't saved
    for cmd in ('CONFSET b.test confset/write_file :on',
                'CONFSET b.test users/confset_remote :1'):
        o.send(cmd)
        l = wait_for(o, lambda l: 'Set [' in l and '<b.test>' in l)
        assert l, f'no reply from b.test to {cmd}'
        assert 'saved' not in l, f'b.test saved it: {l}'
    assert a_conf() == before, "a.test's file changed"

    # include blocks are never written
    o.send('CONFSET a.test include/x.conf/key :1')
    l = wait_for(o, lambda l: 'was not saved' in l)
    assert l and 'include blocks' in l, f'include written: {l}'
    assert a_conf() == before, 'file changed for an include block'
