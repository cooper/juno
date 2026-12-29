# Copyright (c) 2016, Mitchell Cooper
#
# Created on Mitchells-Mac-mini.local
# Thu Jun 19 19:14:26 EDT 2014
# RegistrationCommands.pm
#
# @name:            'Core::RegistrationCommands'
# @package:         'M::Core::RegistrationCommands'
# @description:     'the core set of pre-registration commands'
#
# @depends.bases+   'RegistrationCommands', 'UserNumerics'
#
# @author.name:     'Mitchell Cooper'
# @author.website:  'https://github.com/cooper'
#
package M::Core::RegistrationCommands;

use warnings;
use strict;
use 5.010;
use utils qw(col keys_values cut_to_limit);

our ($api, $mod, $pool, $me);

our %user_numerics = (
    ERR_INVALIDCAPCMD => [ 410, '%s :Invalid CAP subcommand' ]
);

sub init {

    $mod->register_registration_command(
        keys_values([qw/name code parameters after_reg/], $_)
    ) or return foreach (
    #
    # PARAMS = number of parameters
    # LATER  = true if the command should be handled even after registration
    #
    #   [ NAME      => \&sub            PARAMS  LATER
        [ PING      => sub { 1 },       undef           ],
        [ PONG      => sub { 1 },       undef           ],
        [ CAP       => \&rcmd_cap,      1,      1       ],
        [ NICK      => \&rcmd_nick,     1,              ],
        [ USER      => \&rcmd_user,     4,      1       ],
        [ AWAY      => \&rcmd_away,     undef,          ],
        [ QUIT      => \&rcmd_quit,     undef,          ],
        [ ERROR     => \&rcmd_error,    1,      1       ],
        [ ISUPPORT  => \&rcmd_isupport, undef,          ],
    );

    return 1;
}

####################
### CAPABILITIES ###
####################

my %cap_subcommands = (
    LS   => \&cap_ls,
    LIST => \&cap_list,
    REQ  => \&cap_req,
    END  => \&cap_end
);

# handle a CAP.
sub rcmd_cap {
    my ($conn, $event, $subcmd, @args) = @_;

    # handle the subcommand.
    if (my $code = $cap_subcommands{ uc $subcmd }) {
        return $code->($conn, $event, @args);
    }

    $conn->numeric(ERR_INVALIDCAPCMD => $subcmd);
    return;

}

# CAP LS or REQ during registration: postpone it until CAP END.
sub _cap_suspend {
    my $conn = shift;
    return if $conn->{type} || $conn->{cap_suspend}++;
    $conn->reg_wait('cap');
}

# CAP LS: display the server's available caps.
sub cap_ls {
    my ($conn, $event, @args) = @_;
    _cap_suspend($conn);

    # weed out disabled capabilities
    my @flags = grep { $pool->has_cap($_)->{enabled} }
        $pool->capabilities;

    # IRCv3 version. the highest one the client has sent is kept,
    # but the reply is for the version in this request.
    my $version = defined $args[0] && $args[0] =~ m/^\d+$/ ? $args[0] : 0;
    $conn->{cap_version} = $version
        if $version > ($conn->{cap_version} || 0);

    # with version 302, cap-notify is enabled implicitly and can't be disabled
    if (($conn->{cap_version} || 0) >= 302) {
        $conn->add_cap('cap-notify');
        $conn->{cap_sticky}{'cap-notify'} = 1;
    }

    # add values when present
    if ($version >= 302) {
        my $cap_value = M::Base::Capabilities->can('cap_value');
        @flags = map {
            my $value = $pool->has_cap($_)->{value};
            $value = $cap_value->($conn, $_, $value) if $cap_value;
            length $value ? "$_=$value" : $_;
        } @flags;
    }

    _cap_reply($conn, LS => $version >= 302, @flags);
}

# CAP LIST: display the client's active caps.
sub cap_list {
    my ($conn, $event, @args) = @_;
    my @flags = @{ $conn->{cap_flags} || [] };
    _cap_reply($conn, LIST => ($conn->{cap_version} || 0) >= 302, @flags);
}

# send a CAP LS or LIST reply. for CAP version 302, a list that doesn't fit
# in one line is split, with * before the list on every line but the last.
# older clients can only be sent one line.
sub _cap_reply {
    my ($conn, $subcmd, $v302, @flags) = @_;
    my $target = ($conn->user || $conn)->{nick} // '*';
    my $max = 510 - length ":$$me{name} CAP $target $subcmd * :";
    my @lines = ([]);
    foreach my $flag (@flags) {
        push @lines, [] if $v302 && @{ $lines[-1] } &&
            length("@{ $lines[-1] } $flag") > $max;
        push @{ $lines[-1] }, $flag;
    }
    my $last = pop @lines;
    $conn->early_reply(CAP => "$subcmd * :@$_") for @lines;
    $conn->early_reply(CAP => "$subcmd :@$last");
}

# CAP REQ: client requests a capability.
sub cap_req {
    my ($conn, $event, @args) = @_;
    _cap_suspend($conn);

    # handle each capability, from left to right.
    my (%want, $nak);
    foreach my $item (map { split / / } @args) {
        $item = col($item);
        my ($m, $flag) = ($item =~ m/^([-]?)(.+)$/);
        next unless length $flag;

        # no such flag, or the capability is not enabled.
        # capability names are case-sensitive.
        my $cap = $pool->has_cap($flag);
        if (!$cap || !$cap->{enabled} || $cap->{name} ne $flag) {
            $nak++;
            last;
        }

        # attempted to remove a sticky flag
        if ($m eq '-' && ($cap->{sticky} || $conn->{cap_sticky}{$flag})) {
            $nak++;
            last;
        }

        $want{$flag} = $m ne '-';
    }

    # sending NAK; don't change anything.
    if ($nak) {
        $conn->early_reply(CAP => "NAK :@args");
        return;
    }

    $conn->add_cap(grep { $want{$_} } keys %want);
    $conn->remove_cap(grep { !$want{$_} } keys %want);
    $conn->early_reply(CAP => "ACK :@args");
}

# CAP END: capability negotiation complete.
sub cap_end {
    my ($conn, $event) = @_;
    return if $conn->{type};
    $conn->reg_continue('cap') if delete $conn->{cap_suspend};
}

#########################
### USER REGISTRATION ###
#########################

sub rcmd_nick {
    my ($conn, $event, @args) = @_;
    my $nick = col(shift @args);

    # nick exists.
    if ($pool->nick_in_use($nick)) {
        $conn->numeric(ERR_NICKNAMEINUSE => $nick);
        return;
    }

    # invalid characters.
    if (!utils::validnick($nick)) {
        $conn->numeric(ERR_ERRONEUSNICKNAME => $nick);
        return;
    }

    # if a nick was already reserved, release it.
    my $old_nick = delete $conn->{nick};
    $pool->release_nick($old_nick) if defined $old_nick;

    # set the nick.
    $pool->reserve_nick($nick, $conn);
    $conn->{nick} = $nick;
    $conn->fire(reg_nick => $nick);
    $conn->reg_continue('id1');

}

sub rcmd_user {
    my ($conn, $event, @args) = @_;

    # already registered.
    if ($conn->{type}) {
        $conn->numeric('ERR_ALREADYREGISTRED');
        return;
    }

    $conn->{ident} = $args[0];
    $conn->{real}  = cut_to_limit('realname', $args[3]);
    $conn->fire(reg_user => @args[0,3]);
    $conn->reg_continue('id2');
}

# AWAY before registration, with IRCv3 draft/pre-away. the reason is kept on
# the connection, so the user made from it at registration starts out away.
sub rcmd_away {
    my ($conn, $event, $reason) = @_;

    # without the capability, AWAY is unknown until registration.
    if (!$conn->has_cap('draft/pre-away')) {
        $conn->numeric(ERR_UNKNOWNCOMMAND => 'AWAY');
        return;
    }

    # setting
    if (length $reason) {
        $conn->{away} = cut_to_limit('away', $reason);
        $conn->numeric('RPL_NOWAWAY');
        return;
    }

    # unsetting
    $conn->numeric('RPL_UNAWAY') if defined delete $conn->{away};
}

################
### ISUPPORT ###
################

# ISUPPORT before registration is only accepted with draft/extended-isupport.
# the tokens which depend on the connection class aren't sent until
# registration, when the whole list is sent again.
# https://ircv3.net/specs/extensions/extended-isupport
sub rcmd_isupport {
    my ($conn, $event) = @_;
    if (!$conn->has_cap('draft/extended-isupport')) {
        $conn->numeric(ERR_UNKNOWNCOMMAND => 'ISUPPORT');
        return;
    }
    $conn->send_isupport;
}

###########################
### DISCONNECT MESSAGES ###
###########################

# not used for registered users.
sub rcmd_quit {
    my ($conn, $event, $arg) = @_;
    my $reason = $arg // 'leaving';
    $conn->done("~ $reason");
}

sub rcmd_error {
    my ($conn, $event, @args) = @_;
    my $reason = "Received ERROR: @args";
    $conn->done($reason);
}

$mod
