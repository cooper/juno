# IRCv3

juno supports the following [IRCv3](http://ircv3.net) extensions.

* [capability negotiation](https://ircv3.net/specs/extensions/capability-negotiation)
* [cap-notify](https://ircv3.net/specs/extensions/capability-negotiation#cap-notify)
* [monitor](https://ircv3.net/specs/extensions/monitor)
    * [extended-monitor](https://ircv3.net/specs/extensions/extended-monitor)
* [message-tags](https://ircv3.net/specs/extensions/message-tags),
  including `TAGMSG` and client-only tags
* [batch](https://ircv3.net/specs/extensions/batch)
    * [netsplit and netjoin](https://ircv3.net/specs/batches/netsplit)
* [account-tag](https://ircv3.net/specs/extensions/account-tag)
* [account-notify](https://ircv3.net/specs/extensions/account-notify)
* [account-extban](https://ircv3.net/specs/extensions/account-extban)
  (`$r:account`; see [Core::Matchers](modules.md#core))
* [extended-join](https://ircv3.net/specs/extensions/extended-join)
* [away-notify](https://ircv3.net/specs/extensions/away-notify)
* [pre-away](https://ircv3.net/specs/extensions/pre-away)
  (draft, as `draft/pre-away`)
* [chghost](https://ircv3.net/specs/extensions/chghost)
* [echo-message](https://ircv3.net/specs/extensions/echo-message)
* [invite-notify](https://ircv3.net/specs/extensions/invite-notify)
* [multi-prefix](https://ircv3.net/specs/extensions/multi-prefix)
* [userhost-in-names](https://ircv3.net/specs/extensions/userhost-in-names)
* [no-implicit-names](https://ircv3.net/specs/extensions/no-implicit-names)
* [sasl](https://ircv3.net/specs/extensions/sasl-3.2)
* [message-ids](https://ircv3.net/specs/extensions/message-ids)
* [labeled-response](https://ircv3.net/specs/extensions/labeled-response)
* [server-time](https://ircv3.net/specs/extensions/server-time)
* [bot-mode](https://ircv3.net/specs/extensions/bot-mode)
* [draft/oper-tag](https://ircv3.net/specs/extensions/oper-tag)
  (work in progress; see [User options](config.md#user-options))
* [standard-replies](https://ircv3.net/specs/extensions/standard-replies)
* [setname](https://ircv3.net/specs/extensions/setname)
  (with the [Setname](modules.md#setname) module)
* [message-redaction](https://ircv3.net/specs/extensions/message-redaction)
  (draft, as `draft/message-redaction`; with the [Redact](modules.md#redact)
  module)
* [UTF8ONLY](https://ircv3.net/specs/extensions/utf8-only)
  (with the [Utf8Only](modules.md#utf8only) module)
* [read-marker](https://ircv3.net/specs/extensions/read-marker), as
  `draft/read-marker` (with the [ReadMarker](modules.md#readmarker) module)
* [extended-isupport](https://ircv3.net/specs/extensions/extended-isupport)
  (draft, as `draft/extended-isupport`)
* [WebSocket](https://ircv3.net/specs/extensions/websocket)
  (with the [WebSocket](modules.md#websocket) module; see
  [WebSocket](config.md#websocket))

## Notes

* With `draft/pre-away`, `AWAY` is accepted before registration, and the user
  starts out away. `AWAY *` means not present, for no particular reason. It is
  relayed between servers as `*`, but clients without `draft/pre-away` see
  `Not present` in `RPL_AWAY` (301) and in `AWAY` for `away-notify`.

* Message tags are only relayed over JELP links. TS6 has no message tags, so
  `TAGMSG` is not sent to TS6 servers, and messages from them get a new `msgid`
  and `time` from the first juno server they reach.
* Each tag is only sent to clients with the capability it belongs to: `account`
  with `account-tag`, `batch` with `batch`, `label` with `labeled-response`,
  `time` with `server-time`, `draft/oper` with `draft/oper-tag`, and all others
  with `message-tags`.
* `draft/oper` is on messages from users who are IRC operators, on this server
  or any other, wherever `account` and `bot` are: `PRIVMSG`, `NOTICE`,
  `TAGMSG`, and what users send to their channels, like `JOIN`, `PART`,
  `KICK`, `MODE`, `TOPIC`, `NICK` and `QUIT`. Numerics aren't tagged. Whether it has a value,
  and who sees it, is set with `[ users ] oper_tag`.
* Client-only tags can be blocked with `[ users ] client_tag_deny` (see
  [User options](config.md#user-options)), which is advertised as
  `CLIENTTAGDENY` in `RPL_ISUPPORT`. With nothing blocked, the token isn't
  sent, and clients can assume every client-only tag is allowed.
* `draft/ACCOUNTREQUIRED` from
  [account-registration](https://ircv3.net/specs/extensions/account-registration)
  is in `RPL_ISUPPORT` for users who had to log in to connect, with
  `[ users ] require_account` (see [User options](config.md#user-options)).
  A client that ends registration without logging in gets
  `FAIL * ACCOUNT_REQUIRED` and is disconnected. With
  `draft/extended-isupport`, clients can see the token before registering by
  sending `ISUPPORT`, but only if no user class sets `require_account = off`,
  since the class isn't known until registration. When one does, the token
  waits for registration, and the `FAIL` is what tells a client before that.
* Client tag data is limited to 4094 bytes. A line with more is rejected with
  `ERR_INPUTTOOLONG` (417). The tag data doesn't count toward the `bytes_line`
  limit of the connection class.
* Clients can send batches
  ([client-batch](https://ircv3.net/specs/extensions/client-batch), a draft)
  of the types modules register, once they have the capability each type
  needs. No module registers one yet; `draft/multiline` will be the first.
  While a batch is open, a line that isn't part of it is dropped, and so is
  the batch. Errors are `FAIL BATCH` with `INVALID_REFTAG`, `UNKNOWN_TYPE`,
  `TIMEOUT`, or `TOO_LONG` for a batch over the `batch_lines` or
  `batch_bytes` limits (see [Maximum values](config.md#maximum-values)). The
  response to a batch gets the label of the `BATCH` which opened it.
* The `sasl` capability is offered once the SASL agent named in
  `[ services ] saslserv` is on the network. Its value is the list of
  mechanisms services offer (e.g. `sasl=PLAIN,EXTERNAL,SCRAM-SHA-256`), which
  they send with TS6 `ENCAP * MECHLIST` or JELP `SASLMECHLIST`. Until a list
  has been received (for example, on a JELP-only network whose services don't
  send one), `sasl` is offered with no value, and clients just try a
  mechanism. A change to the list is sent to `cap-notify` clients with
  `CAP NEW`. The list is forgotten when the SASL agent leaves the network.
* Once the list is known, `AUTHENTICATE` with a mechanism that isn't on it gets
  `RPL_SASLMECHS` (908) and `ERR_SASLFAIL` (904) right away.
* Every mechanism services offer is relayed. For `EXTERNAL`, TLS listeners ask
  for a client certificate (any certificate is accepted, and none is required),
  and its SHA-256 fingerprint, in lowercase hex, is sent to services when
  authentication starts.
* [WHOX](https://ircv3.net/specs/extensions/whox) (`WHO <mask> %<fields>`)
  is supported, which clients use with `account-notify` and `extended-join` to
  track accounts. Like other servers, the account field (`a`) is `0` for a
  user who isn't logged in, the idle time (`l`) is `0` for users on other
  servers, and the op level (`o`) is always `n/a`. Other empty fields are `*`.
* `ISUPPORT` sends the `RPL_ISUPPORT` (005) list again. Before registration,
  it is only accepted with `draft/extended-isupport`, and tokens that depend
  on the connection class (`CHANLIMIT` and `MONITOR`) are left out until the
  full list is sent at registration. With both `batch` and
  `draft/extended-isupport`, every 005 is sent in a `draft/isupport` batch,
  including those at registration and in reply to `VERSION`.
