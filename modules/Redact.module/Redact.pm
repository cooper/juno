# Copyright (c) 2026, Mitchell Cooper
#
# @name:            'Redact'
# @package:         'M::Redact'
# @description:     'IRCv3 message redaction'
#
# @depends.bases+   'UserCommands', 'Capabilities', 'UserNumerics'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
package M::Redact;

use warnings;
use strict;
use 5.010;

use utils qw(conf irc_lc);

our ($api, $mod, $pool, $me);

our $CAP = 'draft/message-redaction';

# juno keeps no message history, so to know who may redact a message, it
# remembers recent ones: msgid => [ source ID, target, time ]. the target is
# a lowercase channel name or the UID of the user it was sent to. @order holds
# the same entries oldest first, so old ones can be forgotten cheaply.
our (%messages, @order);

sub init {

    # register REDACT user command.
    $mod->register_user_command_new(
        name        => 'REDACT',
        code        => \&redact,
        description => 'delete a message',
        parameters  => '* * :(opt)'
    ) or return;

    # register capability.
    $mod->register_capability($CAP) or return;

    # remember messages as they pass through this server, whether they were
    # sent here or are only relayed.
    foreach my $type (qw(channel user)) {
        foreach my $cmd (qw(privmsg notice tagmsg)) {
            $pool->on("$type.$cmd" => \&remember,
                name    => 'redact.remember',
                with_eo => 1
            );
        }
    }

    # JELP support.
    $mod->add_companion_submodule('JELP::Base', 'JELP');

    return 1;
}

# how long msgids are remembered, in seconds
sub keep { conf('redact', 'keep') || 3600 }

# a PRIVMSG, NOTICE, or TAGMSG reached its target.
sub remember {
    my ($target, $event, $source, $message, $tags) = @_;
    my $msgid = $tags && $tags->{msgid};
    return if !length $msgid || ref $msgid;
    my $t_key = $target->isa('channel') ? irc_lc($target->name) : $target->id;
    my $entry = $messages{$msgid} = [ $source->id, $t_key, time, $msgid ];
    push @order, $entry;
    forget();
}

# forget messages older than the keep time.
sub forget {
    my $oldest = time - keep();
    while (@order && $order[0][2] < $oldest) {
        my $entry = shift @order;
        delete $messages{ $entry->[3] }
            if $messages{ $entry->[3] } && $messages{ $entry->[3] } == $entry;
    }
}

# https://ircv3.net/specs/extensions/message-redaction
sub redact {
    my ($user, $event, $t_name, $msgid, $reason) = @_;

    # like TAGMSG, this is only for clients with the capability.
    if (!$user->has_cap($CAP)) {
        $user->numeric(ERR_UNKNOWNCOMMAND => 'REDACT');
        return;
    }

    my $fail = sub {
        $user->sendstd_cap($CAP => FAIL => REDACT => @_);
        return;
    };

    # find the channel or user.
    my $target =
        $pool->lookup_channel($t_name) ||
        $pool->lookup_user_nick($t_name)
        or return $fail->(INVALID_TARGET => $t_name,
            "You cannot delete messages from $t_name");
    my $channel = $target->isa('channel') ? $target : undef;
    my $t_key   = $channel ? irc_lc($channel->name) : $target->id;

    # the message must be one we remember, sent to this target.
    forget();
    my $entry = $messages{$msgid};
    my $unknown = sub {
        $fail->(UNKNOWN_MSGID => $t_name, $msgid,
            'This message does not exist or is too old');
    };
    return $unknown->() if !$entry || $entry->[1] ne $t_key;
    my ($source_id, undef, $time) = @$entry;

    # users may redact their own messages within the window. chanops may
    # redact any message in their channel.
    my $own     = $source_id eq $user->id;
    my $window  = conf('redact', 'window');
    my $in_time = !$window || time - $time <= $window;
    my $chanop  = $channel && $channel->user_has_basic_status($user);

    if (!$chanop && !($own && $in_time)) {

        # it's theirs, but too late.
        return $fail->(REDACT_WINDOW_EXPIRED => $t_name, $msgid, $window,
            'You can no longer edit this message')
            if $own;

        # someone else's message which they could see: in a channel they are
        # in, or sent to them. otherwise, don't let on that it exists.
        my $saw = $channel ? $channel->has_user($user) : $target == $user;
        return $unknown->() if !$saw;
        return $fail->(REDACT_FORBIDDEN => $t_name, $msgid,
            'You are not authorised to delete this message');
    }

    do_redact($user, $target, $msgid, $reason);
    utils::broadcast(redact => $user, $target, $msgid, $reason);
    return 1;
}

# relay a REDACT to local clients with the capability: the members of the
# channel or the user the message was sent to, and the source, if local.
sub do_redact {
    my ($source, $target, $msgid, $reason) = @_;
    delete $messages{$msgid};

    my @users = $target->isa('channel') ?
        grep { !$_->is_mode('deaf') } $target->users : $target;
    push @users, $source if $source->isa('user');

    my $line = message->new(
        command  => 'REDACT',
        params   => [ $target->name, $msgid, length $reason ? $reason : () ],
        sentinel => length $reason
    );
    user::sendfrom_to_many_with_opts($source, $line, { cap => $CAP }, @users);
    return 1;
}

$mod
