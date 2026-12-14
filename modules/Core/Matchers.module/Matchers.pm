# Copyright (c) 2009-16, Mitchell Cooper
#
# @name:            "Core::Matchers"
# @package:         "M::Core::Matchers"
# @description:     "the core set of mask matchers"
#
# @depends.bases+   'Matchers'
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package M::Core::Matchers;

use warnings;
use strict;
use 5.010;

use utils qw(irc_match irc_lc);

our ($api, $mod, $me);

sub init {
    $mod->register_matcher(
        name => 'standard',
        code => \&standard_matcher
    ) or return;

    $mod->register_matcher(
        name => 'oper',
        code => \&oper_matcher
    ) or return;

    $mod->register_matcher(
        name => 'account',
        code => \&account_matcher
    ) or return;

    # advertise the extended masks. see issue #211.
    $me->on(supported => sub {
        my ($me, $event, $supported, $yes, $user) = @_;
        $supported->{EXTBAN}        = '$,or';
        $supported->{ACCOUNTEXTBAN} = 'r';
    }, 'matchers.extban');

    return 1;
}

sub standard_matcher {
    my ($event, $user, @list) = @_;
    foreach my $mask ($user->full, $user->fullreal, $user->fullip) {
        return $event->{matched} = 1 if irc_match($mask, @list);
    }
    return;
}

sub oper_matcher {
    my ($event, $user, @list) = @_;
    return unless $user->is_mode('ircop');

    foreach my $item (@list) {

        # just check if opered.
        return $event->{matched} = 1 if $item eq '$o';

        # match a specific oper flag.
        next unless $item =~ m/^\$o:(.+)/;
        return $event->{matched} = 1 if $user->has_flag($1);

    }

    return;
}

# $r matches any user logged in to an account.
# $r:mask matches the account name, which can include wildcards.
#
# this only looks at the account name, so it works with any services which
# log users in.
#
sub account_matcher {
    my ($event, $user, @list) = @_;
    return if !$user->{account};

    # irc_match() only lc()s the subject, so apply the casemapping here.
    my $act_name = irc_lc($user->{account}{name});

    foreach my $item (@list) {

        # just check if logged in.
        return $event->{matched} = 1 if $item eq '$r';

        # match the account name.
        next unless $item =~ m/^\$r:(.+)/;
        return $event->{matched} = 1 if irc_match($act_name, $1);

    }

    return;
}

$mod
