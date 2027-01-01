# Copyright (c) 2026, Mitchell Cooper
#
# ReadMarker.pm
#
# @name:            'ReadMarker'
# @package:         'M::ReadMarker'
# @description:     'IRCv3 read markers (draft/read-marker)'
#
# @depends.bases+   'UserCommands', 'Capabilities'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
# A read marker is the time of the last message a user has read in a channel
# or private conversation. A user's clients share them, so a phone and a
# desktop agree on what has been read. They only ever move forward.
#
# Where they're kept:
#
#   logged in       per account. the server with the Account module keeps them
#                   in its database; every other server keeps the ones it hears
#                   about in memory. changes go to every server over JELP, and
#                   the Account server sends an account's markers to a server
#                   just before a client there logs in to it with SASL.
#
#   not logged in   per connection, in memory, until it closes.
#
package M::ReadMarker;

use warnings;
use strict;
use 5.010;

use Time::Local qw(timegm);
use utils qw(irc_lc broadcast);

our ($api, $mod, $pool, $me);

# account name (lowercase) => { target (irc_lc'd) => time }, on servers
# without the Account module. it's in the pool so it survives a reload.
my $markers;

my $cap = 'draft/read-marker';

sub init {
    $markers = $pool->{read_markers} ||= {};

    $mod->register_capability($cap) or return;

    $mod->register_user_command_new(
        name        => 'MARKREAD',
        code        => \&ucmd_markread,
        description => 'get or set the read marker for a channel or nick',
        parameters  => '*(opt) *(opt)'
    ) or return;

    # MARKREAD for a channel goes to a client after its JOIN, before the
    # end of NAMES.
    $pool->on('channel.local_user_joining' => \&on_joining,
        'read.marker.join');

    # protocol submodules
    $mod->add_companion_submodule('JELP::Base', 'JELP');

    return 1;
}

###############
### STORAGE ###
################################################################################

# true if markers are kept in the Account module's database here.
sub in_database { defined &M::Account::read_marker }

# the account a user is logged in to, lowercased, or undef.
sub account_of {
    my $user = shift;
    return $user->{account} ? lc $user->{account}{name} : undef;
}

# an account's read marker for a target, or undef.
sub account_marker {
    my ($act_name, $key) = @_;
    return M::Account::read_marker($act_name, $key) if in_database();
    return $markers->{$act_name}{$key};
}

# move an account's read marker forward. returns true if it moved.
sub set_account_marker {
    my ($act_name, $key, $time) = @_;
    my $old = account_marker($act_name, $key);
    return if defined $old && $old ge $time;
    if (in_database()) {
        M::Account::set_read_marker($act_name, $key, $time);
    }
    else {
        $markers->{$act_name}{$key} = $time;
    }
    return 1;
}

# a user's read marker for a target, or undef.
sub user_marker {
    my ($user, $key) = @_;
    my $act_name = account_of($user);
    return account_marker($act_name, $key) if defined $act_name;
    return $user->{read_markers}{$key};
}

# move a user's read marker forward. returns true if it moved.
sub set_user_marker {
    my ($user, $key, $time) = @_;
    my $act_name = account_of($user);
    return set_account_marker($act_name, $key, $time) if defined $act_name;
    my $old = $user->{read_markers}{$key};
    return if defined $old && $old ge $time;
    $user->{read_markers}{$key} = $time;
    return 1;
}

# forget an account's markers. the Account module calls this when it deletes
# the account; the other servers hear about it over JELP.
sub forget_account {
    my ($act_name, $from_server) = @_;
    $act_name = lc $act_name;
    M::Account::delete_read_markers($act_name) if in_database();
    delete $markers->{$act_name};
    broadcast(read_marker => $me, '*', $act_name, '*', '*')
        if !$from_server;
    return 1;
}

##################
### TIMESTAMPS ###
################################################################################

# a timestamp=YYYY-MM-DDThh:mm:ss.sssZ parameter as a time in that same form,
# or undef if it isn't a real time. fractions of a second are cut or padded
# to milliseconds, so that times compare as strings.
sub parse_stamp {
    my $stamp = shift // return;
    my ($y, $mo, $d, $h, $mi, $s, $frac) = $stamp =~ m/^timestamp=
        (\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,9}))?Z$/x
        or return;
    eval { timegm($s, $mi, $h, $d, $mo - 1, $y); 1 } or return;
    return sprintf '%s-%s-%sT%s:%s:%s.%sZ',
        $y, $mo, $d, $h, $mi, $s, substr(($frac // '').'000', 0, 3);
}

# true if a time is one of ours, as sent over JELP.
sub valid_time {
    my $time = shift // return;
    return $time =~ m/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$/;
}

###################
### TO CLIENTS ###
################################################################################

# send a local user a MARKREAD for a target.
sub send_marker {
    my ($user, $target, $time) = @_;
    $user->sendme(message->new(
        command => 'MARKREAD',
        params  => [ $target, defined $time ? "timestamp=$time" : '*' ]
    ));
}

# a marker moved. every local client of the account with the capability
# hears about it, except $except, which has already been answered.
sub tell_account {
    my ($act_name, $target, $time, $except) = @_;
    foreach my $user ($pool->real_local_users) {
        next if $except && $user == $except;
        next if !$user->has_cap($cap);
        my $act = account_of($user);
        next if !defined $act || $act ne $act_name;
        send_marker($user, $target, $time);
    }
}

# a local user joined a channel.
sub on_joining {
    my ($channel, $event, $user) = @_;
    return if !$user->has_cap($cap);
    send_marker($user, $channel->name,
        user_marker($user, irc_lc($channel->name)));
}

################
### MARKREAD ###
################################################################################

# FAIL MARKREAD. clients with the capability get FAIL even without
# standard-replies; others get a notice.
sub markread_fail {
    my ($user, @args) = @_;
    return $user->conn->_send_std(FAIL => MARKREAD => @args)
        if $user->has_cap($cap);
    $user->sendfail(MARKREAD => @args);
}

# a channel or nick, whether it exists or not.
sub valid_target {
    my $target = shift;
    return utils::validchan($target, 1) || utils::validnick($target, 1);
}

# MARKREAD <target>              get
# MARKREAD <target> <timestamp>  set
sub ucmd_markread {
    my ($user, $event, $target, $stamp) = @_;

    return markread_fail($user, NEED_MORE_PARAMS => 'Missing parameters')
        if !length $target;
    return markread_fail($user, INVALID_PARAMS => $target,
        'Invalid target')
        if !valid_target($target);
    my $key = irc_lc($target);

    # get
    return send_marker($user, $target, user_marker($user, $key))
        if !defined $stamp;

    # set. a time in the future is now.
    my $time = parse_stamp($stamp);
    return markread_fail($user, INVALID_PARAMS => $stamp,
        'Invalid timestamp')
        if !defined $time;
    my $now = message::format_time();
    $time = $now if $time gt $now;

    my $moved = eval { set_user_marker($user, $key, $time) };
    if ($@) {
        L("Can't set read marker for $$user{nick} on $target: $@");
        return markread_fail($user, INTERNAL_ERROR => $target,
            'The read timestamp could not be set');
    }

    # it didn't move forward. the user gets the one we have.
    if (!$moved) {
        send_marker($user, $target, user_marker($user, $key));
        return 1;
    }

    # it moved. the user hears it first, then their other clients here, then
    # the other servers.
    send_marker($user, $target, $time);
    my $act_name = account_of($user) // return 1;
    tell_account($act_name, $target, $time, $user);
    broadcast(read_marker => $me, '*', $act_name, $target, $time);
    return 1;
}

############
### JELP ###
################################################################################

# a marker from another server: everywhere ('*') or just for us.
sub remote_marker {
    my ($act_name, $target, $time) = @_;
    $act_name = lc $act_name;

    # the account was deleted.
    return forget_account($act_name, 1) if $target eq '*' && $time eq '*';

    # it goes to clients as is, so it has to be one parameter. other servers
    # may have other limits, so it isn't checked against ours.
    return if !valid_time($time) || $target !~ m/^[^:\s,][^\s,]*$/;
    my $moved = eval { set_account_marker($act_name, irc_lc($target), $time) };
    if ($@) {
        L("Can't set read marker for $act_name on $target: $@");
        return;
    }
    tell_account($act_name, $target, $time) if $moved;
    return 1;
}

# send a server an account's markers. the Account module does this before a
# client on that server logs in to the account.
sub send_account_markers {
    my ($server, $act_name) = @_;
    return if !in_database();
    my %times = M::Account::read_markers(lc $act_name);
    $server->forward(read_marker => $me, $server->name, lc $act_name,
        $_, $times{$_}) foreach sort keys %times;
    return 1;
}

$mod
