# Bot mode.
from lib.harness import *

@test
def bot_mode():
    bot = client('bot', A, caps=ALL)
    a = client('bw', A, caps=ALL)
    c = client('bc', B, caps=ALL)
    bot.send(f'MODE {bot.nick} +B')
    drain(bot)
    join(f'#bot{next(_n)}', bot, a)  # users are +i; WHO needs a shared channel
    bot.send(f'PRIVMSG {a.nick} :beep')
    bot.send(f'PRIVMSG {c.nick} :beep')
    la, lc = drain(a, c, t=1.2)
    p = find(la, lambda l: 'PRIVMSG' in l)
    assert p and 'bot' in tags_of(p[0]), f'no bot tag locally: {p}'
    p = find(lc, lambda l: 'PRIVMSG' in l)
    assert p and 'bot' in tags_of(p[0]), f'no bot tag remotely: {p}'
    a.send(f'WHOIS {bot.nick}')
    w = a.read(1)
    assert find(w, lambda l: ' 335 ' in l), f'no RPL_WHOISBOT: {w}'
    a.send(f'WHO {bot.nick}')
    w = a.read(1)
    r = find(w, lambda l: ' 352 ' in l)
    assert r and 'B' in strip_tags(r[0]).split(' ')[8], f'no B in WHO flags: {r}'
