# Copyright (c) 2010-16, Mitchell Cooper
#
# @name:            "JELP::Base"
# @package:         "M::JELP::Base"
#
# @depends.modules+ 'API::Methods'
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::JELP::Base;

use warnings;
use strict;
use 5.010;

use utils qw(col trim notice v set_v conf);
use Scalar::Util qw(blessed);

our ($api, $mod, $pool, $me);

# relaying commands a server has no handler for (issue #381).
#
# %local_rules  command => { relay, sensitive, mod }, for the commands which
#               loaded modules handle and which may be relayed. relay is 'b'
#               (broadcast) or 't' (only to the server in a for tag). these
#               are sent in this server's FWD.
#
# %rules        command => { relay, sensitive, sid }, the rules other servers
#               have sent in FWD, so this server can relay their commands. the
#               first one learned wins.
#
# %far_bursts   command => { code, mod }. a module whose burst is an exchange
#               between two servers (BAN, ACCT) lists the command which starts
#               it in %jelp_far_bursts, with the code that starts it. when a
#               server which also handles it is reached only through servers
#               which don't, the code is called with that server, so the two
#               can sync across the gap.
#
# %handlers     command => { module name => 1 }, for every command handled here.
#
our (%local_rules, %rules, %far_bursts, %handlers);

# JELP versions
our $JELP_CURRENT  = '22.00';
our $JELP_MIN      = '22.00';

sub init {
    $me->{proto} = $JELP_CURRENT;
    
    # register methods.
    $mod->register_module_method('register_jelp_command'    ) or return;
    $mod->register_module_method('register_global_command'  ) or return;
    $mod->register_module_method('register_outgoing_command') or return;

    # module events.
    $api->on('module.unload' => \&on_unload, with_eo => 1);
    $api->on('module.init'   => \&module_init,
        name    => '%jelp_outgoing_commands',
        with_eo => 1
    );

    # connection events.
    $pool->on('connection.initiate_jelp_link' => \&initiate_jelp_link,
        name    => 'jelp.initiate',
        with_eo => 1
    );

    # relaying: messages for another server, and commands this server has no
    # handler for but knows how to pass on (see FWD).
    $pool->on('server.jelp_message' => \&_route_for_tag,
        name     => 'jelp.route',
        priority => 100,  # before the command handlers
        with_eo  => 1
    );
    $pool->on('server.jelp_message' => \&_relay_unhandled,
        name     => 'jelp.relay',
        priority => -100, # after the handlers, before ERR_UNKNOWNCOMMAND
        with_eo  => 1
    );

    return 1;
}

#########################################
### Registering JELP command handlers ###
#########################################

sub register_jelp_command {
    my ($mod, $event, %opts) = @_;

    # make sure all required options are present.
    foreach my $what (qw|name code|) {
        next if defined $opts{$what};
        $opts{name} ||= 'unknown';
        L("JELP command $opts{name} does not have '$what' option");
        return;
    }

    my $command = uc $opts{name};
    my $e_name  = "server.jelp_message_$command";

    # how servers which don't understand it may pass it on (see FWD).
    my ($relay, $sensitive) = delete @opts{qw(relay sensitive)};
    if ($relay) {
        if ($relay ne 'broadcast' && $relay ne 'target') {
            L("JELP command $command has unknown relay '$relay'");
            return;
        }
        $local_rules{$command} = {
            relay     => substr($relay, 0, 1),
            sensitive => $sensitive ? 1 : 0,
            mod       => $mod->name
        };
    }

    # attach the event.
    $pool->on($e_name => \&_handle_command,
        priority => 0, # registration commands are 500 priority
        with_eo  => 1,
        %opts,
        name     => "jelp.$command",
        _caller  => $mod->package,
    data => {
        parameters => $opts{parameters} // $opts{params},
        cb_code    => $opts{code}
    });

    # this callback forwards to other servers.
    $pool->on($e_name => \&_forward_handler,
        priority => 0,
        with_eo  => 1,
        _caller  => $mod->package,
        name     => "jelp.$command.forward",
        data     => { forward => $opts{forward} }
    ) if $opts{forward};

    $handlers{$command}{ $mod->name } = 1;
    $mod->list_store_add('JELP_commands', $command);
}

sub register_global_command {
    my ($mod, $event, %opts) = @_;

    # make sure all required options are present
    foreach my $what (qw|name|) {
        next if exists $opts{$what};
        $opts{name} ||= 'unknown';
        L("global command $opts{name} does not have '$what' option");
        return;
    }

    # create a handler that calls ->handle_unsafe().
    $opts{code} = sub {
        my ($server, $msg, $user, @rest) = @_;
        $rest[$#rest] = ':'.$rest[$#rest] if @rest; # sentinel
        $user->handle_unsafe("$opts{name} @rest");
    };

    # pass it on to this base's ->register_jelp_command().
    return register_jelp_command($mod, $event,
        %opts,
        parameters => '-source(user) ...(opt)'
    );

}

sub register_outgoing_command {
    my ($mod, $event, %opts) = @_;

    # make sure all required options are present
    foreach my $what (qw|name code|) {
        next if exists $opts{$what};
        $opts{name} ||= 'unknown';
        L("outgoing JELP command $opts{name} does not have '$what' option");
        return;
    }

    # register to juno
    $opts{name} = lc $opts{name};
    $pool->register_outgoing_handler(
        $mod->name,
        $opts{name},
        $opts{code},
        'jelp'
    ) or return;

    D("JELP outgoing command $opts{name} registered");
    $mod->list_store_add('outgoing_commands', $opts{name});
    return 1;
}

#############################
### Initiating JELP links ###
#############################

sub initiate_jelp_link {
    my $conn = shift;
    $conn->{sent_creds} = 1;
    send_server_server($conn);
}

sub send_server_server {
    my $conn = shift;
    my $name = $conn->{name} // $conn->{want};
    if (!defined $name) {
        L('Trying to send credentials to an unknown server?');
        return;
    }
    $conn->send(sprintf 'SERVER %s %s %s %s %s :%s',
        $me->{sid},
        $me->{name},
        $JELP_CURRENT,
        v('VERSION'),
        time,
        ($me->{hidden} ? '(H) ' : '').$me->{desc}
    );
    $conn->{i_sent_server} = 1;
}

sub send_server_pass {
    my $conn = shift;
    my $name = $conn->{name} // $conn->{want};
    if (!defined $name) {
        L('Trying to send credentials to an unknown server?');
        return;
    }
    $conn->send('PASS '.conf([ 'connect', $name ], 'send_password'));
    $conn->{i_sent_pass} = 1;
}

##########################
### Handling JELP data ###
##########################

# jelp_message(%opts)
# jelp_message($msg)
sub jelp_message {
    my $msg;
    if (scalar @_ == 1 && blessed $_[0]) {
        $msg = shift;
    }
    else {
        $msg = message->new(@_);
    }

    # JELP param handlers and lookup methods.
    $msg->{objectify_function}  = \&_lookup_source;
    $msg->{stringify_function}  = sub { shift->id };
    $msg->{param_package}       = __PACKAGE__;

    return $msg;
}

sub _handle_command {
    my ($server, $event, $msg) = @_;
    $event->cancel('ERR_UNKNOWNCOMMAND');
    jelp_message($msg);

    # figure parameters.
    my ($ok, @params);
    if (my $params = $event->callback_data('parameters')) {
        # $msg->{_event} = $event;
        ($ok, @params) = $msg->parse_params($params);
        return if !$ok;
    }

    # call actual callback.
    $event->callback_data('cb_code')->($server, $msg, @params);

}

sub _forward_handler {
    my ($server, $event, $msg) = @_;
    my $forward = $event->callback_data('forward') or return;

    # forward to children.
    # $server is used here so that it will be ignored.
    #
    # by default, things are forwarded if I have sent MY burst.
    # forward = 2 means don't do it even if THAT server is bursting.
    #
    return if $forward == 2 && $server->{is_burst};

    $server->send_children($msg->data);
}

# -source: insert the message source.
# option server: ensure it's a server
# option user:   ensure it's a user
sub _param_source {
    my ($msg, $param, $opts) = @_;

    # make sure the source exists
    my $source = _lookup_source($msg->{source});
    return if !$source || !blessed $source;

    # make sure the type is right, if specified
    if ($opts->{server}) { $source->isa('server') or return }
    if ($opts->{user})   { $source->isa('user')   or return }

    # make sure the source is reached via the physical server
    my $from_server = $msg->{_physical_server};
    if ($source->location != $from_server) {
        notice(server_protocol_warning =>
            $from_server->notice_info,
            'sent '.$msg->command.' with source '.$source->notice_info.
            ', which is not reached via this uplink'
        );
        return;
    }

    return $source;
}

# -priv: checks if server privs are present
*_param_priv = \&server::protocol::_param_priv;

# server: match an SID.
sub _param_server {
    my ($msg, $param, $opts) = @_;
    return $pool->lookup_server($param);
}

# user: match a UID.
sub _param_user {
    my ($msg, $param, $opts) = @_;
    return $pool->lookup_user($param);
}

# channel: match a channel name.
sub _param_channel {
    my ($msg, $param, $opts) = @_;
    return $pool->lookup_channel((split ',', $param)[0])
}

# ts: match a timestamp.
sub _param_ts {
    my ($msg, $param, $opts) = @_;
    return if $param =~ m/\D/;
    return $param;
}

# lookup a JELP message source.
sub _lookup_source {
    my $id = shift;
    return $pool->lookup_server($id) || $pool->lookup_user($id);
}

################
### Relaying ###
################

# how a command may be relayed by a server with no handler for it.
# this server's own rules come first, then the first one learned. learned
# rules are only used for commands nothing here handles, so another server
# can't have this one relay a command like SID.
sub rule_for {
    my $command = uc shift;
    return $local_rules{$command} if $local_rules{$command};
    return if $handlers{$command} && %{ $handlers{$command} };
    return $rules{$command};
}

# true if a server handles a command which may be relayed: it listed it in
# FWD, or for this server, a loaded module handles it.
sub handles {
    my ($serv, $command) = (shift, uc shift);
    return $local_rules{$command} if $serv == $me;
    return $serv->{fwd} && $serv->{fwd}{$command};
}

# FWD items for a server, as an array reference: COMMAND:<b|t>[s].
# undef if the server never sent FWD (older versions, TS6).
sub fwd_items {
    my $serv = shift;
    my $rules = $serv == $me ? \%local_rules : $serv->{fwd} or return;
    return [ map {
        my $r = $rules->{$_};
        "$_:$$r{relay}".($r->{sensitive} ? 's' : '')
    } sort keys %$rules ];
}

# store the FWD items a server sent, and learn the rules in them.
sub learn_fwd {
    my ($serv, @items) = @_;
    my %fwd;
    foreach my $item (@items) {
        my ($command, $relay, $flags) = $item =~ m/^([A-Za-z0-9]+):([bt])(s?)$/
            or next;
        $command = uc $command;
        my $rule = $fwd{$command} = {
            relay     => $relay,
            sensitive => $flags ? 1 : 0
        };

        # a rule which differs from one this server already uses.
        my $known = rule_for($command);
        if ($known && ($known->{relay} ne $relay ||
            $known->{sensitive} != $rule->{sensitive})) {
            notice(server_protocol_warning => $serv->notice_info,
                "sent FWD rule $item, which differs from the one in use; ".
                'the one in use is kept');
            next;
        }
        $rules{$command} ||= { %$rule, sid => $serv->id };
    }
    $serv->{fwd} = \%fwd;
}

# true if commands marked sensitive (account data) may go over a link: it uses
# TLS, or its connect block has unsafe_plaintext_accounts. this is the same
# rule as M::Account::may_sync, applied by servers relaying account data
# without Account loaded.
sub sensitive_ok {
    my $link = shift or return;
    my $conn = $link->conn;
    return 1 if $conn && $conn->{ssl};
    return conf([ 'connect', $link->name ], 'unsafe_plaintext_accounts');
}

# like sensitive_ok, but opers are told the first time a command is held back
# on a link.
sub _sensitive_check {
    my ($link, $command) = @_;
    return 1 if sensitive_ok($link);
    notice(server_relay_insecure => $command, $link->notice_info)
        if !$link->{relay_insecure}{$command}++;
    return;
}

# send_to($serv, $command => @args)
#
# like $serv->forward(...), but a server which isn't linked to this one
# directly gets the lines with a for tag, so the servers in between pass them
# on even if they don't understand them. for replies in a burst exchange, and
# for starting one with a server further away (see %far_bursts).
#
sub send_to {
    my ($serv, $command, @args) = @_;
    return if $serv == $me;
    return $serv->forward($command, @args) if $serv->conn;
    my $link  = $serv->location or return;
    my $lines = $pool->outgoing_lines($link, $command, @args) or return;
    my $sid   = $serv->id;
    my @lines = map {
        my $line = $_;
        if (blessed $line) {
            $line->{tags}{for} = $sid;
            $line = $line->data;
        }
        elsif (ref $line) {
            $line = $$line;
        }
        $line =~ s/^\@/\@for=$sid;/ or $line = "\@for=$sid $line";
        $line
    } grep { defined && length } @$lines;
    $link->send(@lines) if @lines;
    return 1;
}

# make sure a relayed message's source is reached through the server it came
# from, like -source does for the messages this server handles.
sub _relay_source_ok {
    my ($server, $msg) = @_;
    my $source = _lookup_source($msg->{source} // '');
    if (!$source || $source->location != $server) {
        notice(server_protocol_warning => $server->notice_info,
            'sent '.$msg->command.' with source '.($msg->{source} // '(none)').
            ', which is not reached via this uplink; not relayed'
        );
        return;
    }
    return 1;
}

# a message with a for tag naming another server is passed on toward it,
# whether this server understands it or not, and isn't handled here.
#
# this is only done for commands with a relay rule, so it's known whether
# they're sensitive. others which have a for tag, such as WHOIS and LINKS,
# are routed by their own handlers, as they always have been.
#
sub _route_for_tag {
    my ($server, $event, $msg) = @_;
    my $sid = $msg->tag('for');
    return if !defined $sid || $sid eq $me->{sid};
    my $command = $msg->command;
    my $rule = rule_for($command) or return;

    # it isn't for this server, so nothing here handles it.
    $event->stop('routed');

    my $target = $pool->lookup_server($sid);
    my $link   = $target ? $target->location : undef;
    if (!$link || $link == $server || $link == $me) {
        notice(server_protocol_warning => $server->notice_info,
            "sent $command for $sid, which can't be reached from here; ".
            'not relayed'
        );
        return;
    }

    _relay_source_ok($server, $msg) or return;
    if ($rule->{sensitive}) {
        _sensitive_check($server, $command) or return;
        _sensitive_check($link,   $command) or return;
    }

    $link->send($msg->data);
}

# a command which nothing here handled, but which another server said may be
# broadcast, is passed on to the other servers as it is. commands which are
# only sent with a for tag are dropped quietly, as they're expected here when
# a directly linked server bursts them without knowing this server doesn't
# handle them.
sub _relay_unhandled {
    my ($server, $event, $msg) = @_;
    return if !$event->pending('ERR_UNKNOWNCOMMAND'); # it was handled
    my $command = $msg->command;
    my $rule = rule_for($command) or return;          # unknown: warn as usual
    $event->cancel('ERR_UNKNOWNCOMMAND');

    # it was for this server, or it's never broadcast.
    return if defined $msg->tag('for') || $rule->{relay} ne 'b';
    _relay_source_ok($server, $msg) or return;
    return if $rule->{sensitive} && !_sensitive_check($server, $command);

    foreach my $link ($me->children) {
        next if $link == $server || !$link->{i_sent_burst};
        next if $rule->{sensitive} && !_sensitive_check($link, $command);
        $link->send($msg->data);
    }
}

# true if a burst exchange starting with $command should be run with $serv,
# which isn't linked here directly: it handles the command, and every server
# between here and there has sent FWD (so it relays) and doesn't handle the
# command (or it would be the one to sync with).
sub far_partner {
    my ($serv, $command) = @_;
    return if $serv == $me || $serv->conn || !handles($serv, $command);
    my ($hop, $hops) = ($serv->{parent}, 0);
    while ($hop && $hop != $me) {
        return if !$hop->{fwd} || handles($hop, $command);
        return if ++$hops > 100;
        $hop = $hop->{parent};
    }
    return $hop && $hop == $me;
}

# start the burst exchanges which should run with a server further away.
# called when it sends FWD, which it does right after it's introduced.
sub start_far_bursts {
    my $serv = shift;
    foreach my $command (sort keys %far_bursts) {
        next if !far_partner($serv, $command);
        D("Starting the $command exchange with $$serv{name} through servers ".
            "which don't handle it");
        $far_bursts{$command}{code}->($serv);
    }
}

#####################
### Module events ###
#####################

sub module_init {
    my ($mod, $event) = @_;

    # burst exchanges which can run with a server further away
    my %far = $mod->get_symbol('%jelp_far_bursts');
    $far_bursts{ uc $_ } = { code => $far{$_}, mod => $mod->name }
        foreach keys %far;

    # register outgoing commands
    my %commands = $mod->get_symbol('%jelp_outgoing_commands');
    $mod->register_outgoing_command(
        name => $_,
        code => $commands{$_}
    ) or return for keys %commands;

    # register incoming commands
    %commands = $mod->get_symbol('%jelp_incoming_commands');
    $mod->register_jelp_command(
        name => $_,
        %{ $commands{$_} }
    ) or return for keys %commands;

    return 1;
}

sub on_unload {
    my ($mod, $event) = @_;
    $pool->delete_outgoing_handler($_, 'jelp')
        foreach $mod->list_store_items('outgoing_commands');
    foreach my $table (\%local_rules, \%far_bursts) {
        delete @$table{ grep { $table->{$_}{mod} eq $mod->name } keys %$table };
    }
    delete $_->{ $mod->name } foreach values %handlers;
    return 1;
}

$mod
