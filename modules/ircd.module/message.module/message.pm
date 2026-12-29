# Copyright (c) 2009-25, Mitchell Cooper
#
# @name:            "ircd::message"
# @package:         "message"
# @description:     "represents an IRC message"
# @version:         ircd->VERSION
#
# @no_bless
# @preserve_sym
#
# @author.name:     "Mitchell Cooper"
# @author.website:  "https://github.com/cooper"
#
package message;

use warnings;
use strict;
use utf8;

use Scalar::Util 'blessed';
use Time::HiRes ();
use utils qw(conf trim col ref_to_list);

our ($api, $mod, $pool, $me);
our $TRUE = \'__TAG_TRUE__';
our ($msgid_base, $msgid_counter);

# tags which are sent only to clients with a specific capability.
# every other tag (msgid, bot, client-only tags, etc.) requires message-tags.
our %tag_caps = (
    account       => 'account-tag',
    batch         => 'batch',
    label         => 'labeled-response',
    time          => 'server-time',
    'draft/oper'  => 'draft/oper-tag'
);

# message->new('data')
# message->new(command => '', params => [], tags => {})
sub new {
    my ($class, @opts) = @_;
    my %opts;
    %opts = (data => shift @opts) if scalar @opts == 1;
    %opts = @opts if !%opts;

    # remove undefined tags
    if (my %tags = ref_to_list($opts{tags})) {
        defined $tags{$_} or delete $tags{$_} for keys %tags;
        $opts{tags} = \%tags;
    }

    # remove undefined parameters
    if (my $params = $opts{params}) {
        $opts{params} = [ grep defined, ref_to_list($params) ];
    }

    # create message
    my $msg = bless {
        tags => {},
        %opts
    }, $class;

    # parse data if provided
    $msg->parse if length $msg->{data};

    return $msg;
}

# parse data
# this is done automatically on construction,
# but it is a public method for if the data is modified
sub parse {
    my $msg = shift;
    return unless length $msg->data;
    my @words = split /\s+/, $msg->data;

    # $word_i = current word
    # $word_n = current word, exluding tags, source, command
    #
    my ($got_tags, $got_source, $got_command);
    my ($word_i, $word_n, $word, $last_word, $redo, @params) = (0, 0);
    WORD: while (defined($word = shift @words)) {
        my $f_char_ref = \substr($word, 0, 1);

        # first word could be message tags.
        if (!$got_source && !$got_tags && $word_i == 0 && $$f_char_ref eq '@') {
            $$f_char_ref = '';

            # separate tags by semicolon. if a key appears more than once,
            # the last one wins. a tag without a value is a boolean.
            my %tags;
            foreach my $tag (split /;/, $word) {
                my ($key, $value) = split /=/, $tag, 2;
                next if !length $key || $key eq '+';
                $tags{$key} = defined $value ? _parse_value($value) : $TRUE;
            }

            ($got_tags, $msg->{tags}) = (1, \%tags);
            $word_n--;
            next WORD;
        }

        # could be the source if we haven't gotten it.
        if (!$got_command && !$got_source && $$f_char_ref eq ':') {
            $$f_char_ref = '';
            ($got_source, $msg->{source}) = (1, $word);
            $word_n--;
            next WORD;
        }

        # otherwise, this is the command if we haven't determined it.
        if (!$got_command) {
            ($got_command, $msg->{command}) = (1, $word);
            $word_n--;
            next WORD;
        }

        # this is for :
        $msg->{_rest}[$word_n] =
            col((split m/\s+/, $msg->data, $word_i + 1)[$word_i])
            if $word_n >= 0;

        # sentinel-prefixed final parameter.
        if ($$f_char_ref eq ':') {
            push @params, $msg->{_rest}[$word_n];
            $msg->{sentinel}++;
            last WORD;
        }

        # other parameter.
        push @params, $word;

    }
    continue {
        $word_i++;
        $word_n++;
        $last_word = $word;
    }

    $msg->{params} = \@params;
    return $msg;
}

# message tag escapes
my %escapes = (
    ':'  => ';',    # \: = semicolon - yes, this is intentional
    's'  => ' ',    # \s = space
    '\\' => '\\',   # \\ = slash
    'r'  => "\r",   # \r = CR
    'n'  => "\n"    # \n = LF
);
my %r_escapes = reverse %escapes;

# parse message tag values.
# an unknown escape is the character itself; a trailing \ is dropped.
sub _parse_value {
    my $value = shift;
    $value =~ s{\\(.?)}{ $escapes{$1} // $1 }gse;
    return $value;
}

# escape message tag values
sub _escape_value {
    my $value = shift;
    return $value if ref $value && $value == $TRUE;
    $value =~ s/([; \\\r\n])/\\$r_escapes{$1}/g;
    return $value;
}

# can a tag be sent to this user or connection?
sub _tag_visible {
    my ($target, $tag) = @_;
    return 1 if !$target;
    return $target->has_cap($tag_caps{$tag} // 'message-tags');
}

# the value of a tag as this user or connection sees it. the draft/oper value
# (the oper's account) is only for opers, unless [ users ] oper_tag is 'all';
# everyone else gets the tag without a value.
sub _tag_value {
    my ($target, $tag, $value) = @_;
    return $value if !$target || $tag ne 'draft/oper';
    return $value if ref $value && $value == $TRUE;
    return $value if (conf('users', 'oper_tag') // '') eq 'all';
    my $user = $target->isa('user') ? $target : $target->{type};
    return $value if blessed $user && $user->isa('user') &&
        $user->is_mode('ircop');
    return $TRUE;
}

# the draft/oper tag for messages from a user, or nothing if the user isn't an
# oper or the tag is off. its value is the oper's account, if they're logged in
# and [ users ] oper_tag is 'opers' or 'all'; otherwise it has no value.
# https://ircv3.net/specs/extensions/oper-tag
sub oper_tag {
    my $user = shift;
    return if !$user->is_mode('ircop');
    my $setting = conf('users', 'oper_tag') or return;
    return $user->{account}{name}
        if $user->{account} && ($setting eq 'opers' || $setting eq 'all');
    return $TRUE;
}

# fetch or construct data
#
# $target is the user or connection that the data is being sent to, if any.
# only the tags it has the capabilities for are included. with no target,
# the data as it was received (if any) is returned, or else all tags are
# included.
#
sub data {
    my ($msg, $target) = @_;
    return $msg->{data} if !$target && length $msg->{data};
    my @parts;

    # message tags. tags from the server come before client-only tags.
    my $tags = $msg->{tags} || {};
    my @tags = sort {
        (substr($a, 0, 1) eq '+') <=> (substr($b, 0, 1) eq '+') || $a cmp $b
    } grep { defined $tags->{$_} && _tag_visible($target, $_) } keys %$tags;
    push @parts, '@'.join ';', map {
        my $value = _tag_value($target, $_, $tags->{$_});
        ref $value && $value == $TRUE ? $_ : "$_="._escape_value($value)
    } @tags if @tags;

    # source. a string is used as-is.
    my $source = $msg->{source};
    if (blessed $source) {
        $source = $msg->source; # connection -> user or server
        my ($str, $changed) = $msg->_stringify($source);
        $source = $changed             ? $str          :
                  $source->can('full') ? $source->full : undef;
    }
    push @parts, ":$source" if length $source;

    # command.
    push @parts, $msg->command if length $msg->command;

    # parameters.
    my ($p, @params) = (0, $msg->params);
    foreach my $param (@params) {

        # handle objects.
        if (blessed $param) {
            my ($str, $changed) = $msg->_stringify($param);
            $param = $changed            ? $str         :
                     $param->can('name') ? $param->name : $param;
        }

        # handle sentinel-prefixed final parameter.
        # an empty final parameter needs the sentinel to survive.
        $param = ":$param" if $p == $#params &&
            ($msg->{sentinel} || !length $param || $param =~ m/^:|\s/);

        push @parts, $param if length $param;
        $p++;
    }

    return "@parts";
}

# force data to be regenerated
sub reset_data {
    my $msg = shift;
    delete $msg->{data};
    return $msg;
}

# set tag value
# no value unset it
sub set_tag {
    my ($msg, $key, $val) = @_;
    $msg->reset_data;
    if (!defined $val) {
        delete $msg->{tags}{$key};
        return;
    }
    $msg->{tags}{$key} = $val;
}

# client-only tags (those starting with '+') as a list of key/value pairs.
# tags whose names don't fit the grammar, '+' [ vendor '/' ] key_name, are
# left out so they're never relayed. the vendor is a host name.
# https://ircv3.net/specs/extensions/message-tags#format
sub client_tags {
    my $tags = shift->{tags} || {};
    return map { $_ => $tags->{$_} }
        grep m{^\+(?:[A-Za-z0-9\-.]+/)?[A-Za-z0-9\-]+\z}, keys %$tags;
}

# true if the message has any client-only tags, valid or not
sub has_client_tags {
    my $tags = shift->{tags} || {};
    return scalar grep { substr($_, 0, 1) eq '+' } keys %$tags;
}

# the client-only tags which are blocked, from [ users ] client_tag_deny, as
# the list for CLIENTTAGDENY in RPL_ISUPPORT. names are without the '+'.
# '*' blocks every client-only tag and is always first; '-name' exempts a tag
# from '*'. there are no duplicates, and entries which mean nothing (a name
# with '*', an exemption without it, or an invalid name) are left out.
# https://ircv3.net/specs/extensions/message-tags#rpl_isupport-tokens
sub client_tag_deny {
    my ($all, %seen, @names);
    foreach my $entry (ref_to_list(conf('users', 'client_tag_deny'))) {
        next if !defined $entry;
        (my $name = trim($entry)) =~ s/^(-?)\+/$1/;
        if ($name eq '*') {
            $all = 1;
            next;
        }
        next if $name !~ m{^-?[A-Za-z0-9][A-Za-z0-9\-./]*$};
        push @names, $name if !$seen{$name}++;
    }
    @names = grep { $all ? /^-/ : !/^-/ } @names;
    return $all ? ('*', @names) : @names;
}

# client-only tags (key/value pairs, as from client_tags) without the ones
# blocked by client_tag_deny
sub allowed_client_tags {
    my %tags = @_;
    my %deny = map { $_ => 1 } client_tag_deny() or return %tags;
    foreach my $key (keys %tags) {
        my $name = substr $key, 1;
        delete $tags{$key} if $deny{'*'} ? !$deny{"-$name"} : $deny{$name};
    }
    return %tags;
}

# a new message ID, unique across the network.
# https://ircv3.net/specs/extensions/message-ids
sub new_msgid {
    $msgid_base //= sprintf '%s-%x', $me->id, Time::HiRes::time() * 1000;
    return $msgid_base.'-'.++$msgid_counter;
}

# a time (the current time if omitted) as an IRCv3 timestamp.
# https://ircv3.net/specs/extensions/server-time
sub format_time {
    my $time = shift // Time::HiRes::time();
    my ($sec, $min, $hour, $mday, $mon, $year) = gmtime $time;
    return sprintf '%04d-%02d-%02dT%02d:%02d:%02d.%03dZ',
        $year + 1900, $mon + 1, $mday, $hour, $min, $sec,
        ($time - int $time) * 1000;
}

# tags for a PRIVMSG, NOTICE, or TAGMSG, shared by every copy of it.
#
# $source_msg is the message as it was received, if any. a message from a
# server keeps the msgid and time chosen by the originating server; a new
# message gets new ones. client-only tags are kept from servers and from
# clients which have negotiated message-tags, except those blocked by
# client_tag_deny.
#
sub privmsgnotice_tags {
    my ($source, $source_msg) = @_;
    my %in = $source_msg ? %{ $source_msg->tags } : ();
    my $from_server = $source_msg && $source_msg->{_physical_server};
    my $from_client = $source->isa('user') && $source->is_local &&
        $source->has_cap('message-tags');

    my %tags = (
        ($source_msg && ($from_server || $from_client) ?
            allowed_client_tags($source_msg->client_tags) : ()),
        msgid => $from_server && !ref $in{msgid} && $in{msgid} || new_msgid(),
        time  => $from_server && !ref $in{time}  && $in{time}  || format_time()
    );

    # these describe the source as this server knows it
    if ($source->isa('user')) {
        $tags{account} = $source->{account}{name} if $source->{account};
        $tags{bot} = $TRUE if $source->is_mode('bot');
        my $oper = oper_tag($source);
        $tags{'draft/oper'} = $oper if defined $oper;
    }

    return \%tags;
}

# new message like this one
sub copy {
    my $msg = shift;
    my $copy = bless { %$msg }, ref $msg;
    $copy->{tags}   = { %{ $msg->{tags} || {} } };
    $copy->{params} = [ $msg->params ];
    return $copy->reset_data;
}

sub raw_cmd {    shift->{command}           }   # command
sub command { uc(shift->{command} // '')    }   # UC'd command
sub tags    { shift->{tags}                 }   # message tags hashref
sub tag     { shift->{tags}{+shift}         }   # fetch a tag value by key
sub params  { @{ shift->{params} || [] }    }   # params list
sub param   { shift->{params}[shift]        }   # fetch a param value by index
sub event   { shift->{_event}               }   # message event

# source always returns an object.
# if an object cannot be found, it returns undef.
sub source {
    my $msg = shift;
    my $source = $msg->{source} or return;

    # it's a string. do a lookup.
    if (!blessed $source) {

        # is there code for looking up sources?
        my ($obj, $changed) = $msg->_objectify($source);
        return $obj if $changed;

        # if not, assume the client protocol.

        # nickname lookup.
        my $str = $source;
        $source = $pool->lookup_user_nick($1) if $str =~ m/^(.+)!.*@.*/;

        # server lookup. fall back to nickname again
        # (e.g. :nick COMMAND w/o ident or host)
        $source ||=
            $pool->lookup_server_name($str) ||
            $pool->lookup_user_nick($str);

        $msg->{source} = $source if $source;
        return $source;
    }

    # it's a connection object.
    #    if registered, use the user or server object.
    #    if not registered, use the connection object.
    if ($source->isa('connection')) {
        return $source->{type} || $source;
    }

    # it's some other object.
    return $msg->{source};
}

# my ($ok, @params) = $msg->parse_params($param_string)
sub parse_params {
    my ($msg, $param_string) = @_;
    my @parameters = split /\s+/, $param_string;

    # code to find matchers from the package.
    my $find_code = sub {
        my $type  = shift;
        ($msg->{param_package} || __PACKAGE__)->can("_param_$type") ||
            __PACKAGE__->can("_any_$type");
    };

    # parse argument type attributes and required parameters.
    my $required_parameters = 0; # number of parameters that will be checked
    my @match_attr;              # matcher attributes (i.e. opt)
    my @match_attr_keys;         # matcher attribute keys in order
    my $i = -1;
    foreach (@parameters) { $i++;

        # type(attribute1,att2:val,att3)
        if (/(.+)\((.+)\)/) {
            $parameters[$i] = $1;
            my $attrs = {};
            my @keys;

            # get the values of each attribute.
            foreach (split ',', $2) {
                my $attr = trim($_);
                my ($name, $val) = split /[:=]/, $attr, 2;
                $attrs->{$name} = defined $val ? $val : 1;
                push @keys, $name;
            }

            $match_attr[$i]      = $attrs;
            $match_attr_keys[$i] = \@keys;
        }

        # no attribute list, no attributes.
        else {
            $match_attr[$i]      = {};
            $match_attr_keys[$i] = [];
        }

        # unless there is an 'opt' (optional) or 'semiopt' attribute
        # or it is one of these fake parameters,
        # increase the required parameter count.
        next if $match_attr[$i]{opt} || $match_attr[$i]{semiopt};
        next if substr($_, 0, 1) eq '-'; # ex: -command or -oper
        next if substr($_, 0, 1) eq '@'; # ex: @from=user (message tags)

        $required_parameters++;
    }

    # $param_i = current actual parameter index
    # $match_i = current matcher index
    # @final   = the modified parameter list
    my ($param_i, $match_i, @final) = (-1, -1);

    # check argument count.
    my @params = $msg->params;
    my $local_user = $msg->source;
    undef $local_user
        unless $local_user && $local_user->isa('user') && $local_user->is_local;
    if (scalar @params < $required_parameters) {
        $local_user->numeric(ERR_NEEDMOREPARAMS => $msg->command)
            if $local_user;
        return (undef, 'Not enough parameters');
    }

    foreach (@parameters) {
        $match_i++;
        my $attrs = $match_attr[$match_i];
        my $attr_keys = $match_attr_keys[$match_i];

        # so basically the dash (-) means that this will not be
        # counted in the required parameters AND that it does
        # not actually have a real parameter associated with it.
        # if it does use a real parameter, DO NOT USE THIS!
        # use (opt) instead if that is the case.

        # is this a fake (ignored) matcher?
        my ($fake, @res) = '';
        if (s/^([-@])//) { $fake = $1 }
        else             { $param_i++ }
        my $type  = $_;
        my $param = $params[$param_i];

        # if this is a tag in the form @tag_name=matcher(opts),
        # extract $param and $type from that.
        if ($fake eq '@' && $type =~ m/^(\w+)=(.+)$/) {
            $param = $msg->tag($1);
            $type  = $2;
        }

        # semi-optional attribute means that the raw parameter is optional,
        # but if it is present, the matcher must yield something. if it is
        # semi-optional and the parameter is not present, this is ok.
        if ($attrs->{semiopt} && !defined $param) {

            # if it's fake and semi-optional, push undef.
            push @final, undef if $fake;
            next;
        }

        # this is a real parameter or a message tag.
        # check all restrictions on it.
        $param = _check_param($param, $attrs);

        # check if the definedness of the parameter is OK.
        my $defined_ok =
            $fake && $fake ne '@' ||    # OK for fake params that aren't tags
            defined $param;             # fall back to the definedness

        # the definedness doesn't matter when it's optional or fake.
        # for semi-optionals, we've already skipped it if the raw parameter
        # was undefined, so it has to be defined at this point.
        return (undef, 'Parameter restriction unsatisfied '.$type)
            if !$defined_ok && !$attrs->{opt};

        # skip this parameter.
        if ($type eq 'skip') {
            next;
        }

        # any string.
        elsif ($type eq '*' || $type eq 'any') {
            @res = $param;
        }

        # rest of the arguments as a list.
        elsif ($type eq '...') {
            @res = @params[$param_i..$#params];
        }

        # rest of arguments, including unaltered whitespace.
        elsif ($type eq ':') {
            @res = $msg->{_rest}[$param_i];
        }

        # last argument, independent of $param_i.
        elsif ($type eq 'last') {
            @res = $params[$#params];
        }

        # at this point, we have to have a code to handle this.
        # fake matchers are called with or without $param, but real ones
        # and message tags require that $param is defined ($defined_ok).
        if (!@res && $defined_ok && (my $param_code = $find_code->($type))) {
            @res = $param_code->($msg, $param, $attrs);
        }

        # still nothing, and the parameter isn't optional.
        if (!@res && !$attrs->{opt} && !$attrs->{nothing}) {
            if (my $err = delete $msg->{error_reply} and $local_user) {
                $local_user->numeric(@$err);
            }
            return (undef, 'Nothing matched the parameter '.$type);
        }

        # this was optional and fake, but nothing matched, so push undef.
        # {nothing} can be set by fake matchers to indicate that the matcher
        # pushes nothing, not even undef, to the parameter list.
        @res = undef if $fake && !@res && !$attrs->{nothing};

        push @final, @res;
    }
    return (1, @final);
}

# check a real parameter against restrictions.
sub _check_param {
    my ($param, $attrs) = @_;
    undef $param
        if defined $param && length $param < ($attrs->{minlen} || 0);
    undef $param
        if defined $param && length $param > ($attrs->{maxlen} || 'inf');
    undef $param
        if defined $param && $attrs->{digit} && $param =~ m/\D/;
    return $param;
}

# object->string. returns ($string, $changed)
sub _stringify {
    my ($msg, $possible_object) = @_;
    my $code = $msg->{stringify_function};
    if (!blessed $possible_object || !$code || ref $code ne 'CODE') {
        return $possible_object;
    }
    my $string = $code->($possible_object);
    return wantarray ? ($string, 1) : $string;
}

# string->object. returns ($object, $changed)
sub _objectify {
    my ($msg, $possible_id) = @_;
    my $code = $msg->{objectify_function};
    if (blessed $possible_id || !$code || ref $code ne 'CODE') {
        return $possible_id;
    }
    my $object = $code->($possible_id);
    return wantarray ? ($object, 1) : $object;
}

# IRCv3.2 batch

# a new batch reference tag
sub new_batch_id {
    $pool->{batch_i} //= 'AAAAAA';
    return $pool->{batch_i}++;
}

# message->new_batch($batch_type, @batch_params)
sub new_batch {
    my ($class, $batch_type, @batch_params) = @_;
    my $id = new_batch_id();
    return __PACKAGE__->new(
        source      => $me,
        command     => 'BATCH',
        params      => [ "+$id", $batch_type, @batch_params ],
        batch_id    => $id,
        sent_batch  => {}
    );
}

# $batch_msg->end_batch
sub end_batch {
    my $batch_msg = shift;
    my $end_batch_msg = __PACKAGE__->new(
        source  => $me,
        command => 'BATCH',
        params  => [ "-$$batch_msg{batch_id}" ]
    );

    # if the batch is nested, its end belongs to the same outer batch
    $end_batch_msg->set_batch($batch_msg->{batch});

    # tell every user who we sent the start verb to that it's over
    foreach my $uid (keys %{ $batch_msg->{sent_batch} }) {
        my $user = $pool->lookup_user($uid) or next;
        $user->send($end_batch_msg);
    }
    
    %{ $batch_msg->{sent_batch} } = ();
    return $end_batch_msg;
}

# my $batch_msg = message->new_batch(...)
# $msg->set_batch($batch_msg)
sub set_batch {
    my ($msg, $batch_msg) = @_;
    return if !$batch_msg || !defined $batch_msg->{batch_id};
    $msg->reset_data;
    $msg->set_tag(batch => $batch_msg->{batch_id});
    $msg->{batch} = $batch_msg;
    return $msg;
}

############################################
### Protocol-independent parameter types ###
############################################

# -message: inserts the message object.
sub _any_message {
    my ($msg, $param, $opts) = @_;
    return $msg;
}

# -event: inserts the event fire object.
sub _any_event {
    my ($msg, $param, $opts) = @_;
    return $msg->{_event};
}

# -data: inserts the raw line of data.
sub _any_data {
    my ($msg, $param, $opts) = @_;
    return $msg->{data};
}

# -command: inserts the command name.
sub _any_command {
    my ($msg, $param, $opts) = @_;
    return $msg->{command};
}

#######################################
### Client protocol parameter types ###
#######################################

# -oper: checks if oper flags are present.
sub _param_oper {
    my ($msg, $param, $opts) = @_;
    my $is_irc_cop = $msg->source->is_mode('ircop');
    my @flags = keys %$opts;
       @flags = 'do that' if !@flags;
    foreach my $flag (@flags) {
        next if $is_irc_cop && $msg->source->has_flag($flag);
        $msg->{error_reply} = [ ERR_NOPRIVILEGES => $flag ];
        return;
    }

    # mark it as optional to say it's ok.
    $opts->{nothing}++;
    return;
}

# server: match a server name.
sub _param_server {
    my ($msg, $param, $opts) = @_;
    my $server = $pool->lookup_server_name($param);

    # not found, send no such server.
    if (!$server) {
        $msg->{error_reply} = [ ERR_NOSUCHSERVER => $param ];
        return;
    }

    return $server;
}

# server_mask: match a mask to a single server.
sub _param_server_mask {
    my ($msg, $param, $opts) = @_;

    # if it's *, always use the local server.
    if ($param eq '*') {
        return $me;
    }

    # otherwise, find the first server to match.
    my $server = $pool->lookup_server_mask($param);

    # not found, send no such server.
    if (!$server) {
        $msg->{error_reply} = [ ERR_NOSUCHSERVER => $param ];
        return;
    }

    return $server;
}

# user: match a nickname.
sub _param_user {
    my ($msg, $param, $opts) = @_;
    my $nickname = (split ',', $param)[0];
    my $user = $pool->lookup_user_nick($nickname);

    # not found, send no such nick.
    if (!$user) {
        $msg->{error_reply} = [ ERR_NOSUCHNICK => $nickname ];
        return;
    }

    return $user;
}

# channel: match a channel name.
sub _param_channel {
    my ($msg, $param, $opts) = @_;
    my $ch_name = (split ',', $param)[0];
    my $channel = $pool->lookup_channel($ch_name);

    # not found, send no such channel.
    if (!$channel) {
        $msg->{error_reply} = [ ERR_NOSUCHCHANNEL => $ch_name ];
        return;
    }

    # if 'inchan' attribute, the requesting user must be in the channel.
    if ($opts->{inchan} && !$channel->has_user($msg->source)) {
        $msg->{error_reply} = [ ERR_NOTONCHANNEL => $channel->name ];
        return;
    }

    return $channel;
}

#################################
### Server message forwarding ###
#################################

# forward to all servers except the source.
sub broadcast {
    my ($msg, $e_name, $amnt) = (shift, shift, 0);
    my $server = $msg->{_physical_server} or return;

    # send to all children.
    foreach ($me->children) {

        # don't send to servers who haven't received my burst.
        next unless $_->{i_sent_burst};

        # don't send to the server we got it from.
        next if $_ == $server;

        $amnt++ if $_->forward($e_name => @_);
    }
    return $amnt;
}

# forward to all servers, even the source.
sub forward_plus_one {
    my ($msg, $e_name, $amnt) = (shift, shift, 0);
    my $server = $msg->{_physical_server} or return;

    # send to all children.
    foreach ($me->children) {

        # don't send to servers who haven't received my burst.
        next unless $_->{i_sent_burst};

        $amnt++ if $_->forward($e_name => @_);
    }
    return $amnt;
}

# forward to specific server(s).
sub forward_to {
    my ($msg, $target, $e_name, @args) = @_;
    blessed $target or return;
    my $amnt = 0;

    # directly to a server or its location.
    if ($target->isa('server')) {
        $target = $target->conn ? $target : $target->location;
        return 0 if $msg->{_physical_server} == $target;
        $amnt++  if $target->forward($e_name => @args);
        return $amnt;
    }

    # to a user's server location.
    if ($target->isa('user')) {
        $target = $target->location;
        return 0 if $msg->{_physical_server} == $target;
        $amnt++  if $target->forward($e_name => @args);
        return $amnt;
    }

    # to servers with members in a channel.
    if ($target->isa('channel')) {
        my %sent = ( $msg->{_physical_server} => 1 );
        foreach my $user ($target->users) {
            next if $sent{ $user->location };
            $amnt++ if $user->forward($e_name => @args);
            $sent{ $user->location }++;
        }
    }

    return 0;
}

# forward to all servers matching a mask except the source.
# returns true if the mask does NOT match the local server.
sub forward_to_mask {
    my ($msg, $mask, $e_name, @args) = @_;
    my $server = $msg->{_physical_server} or return;

    # send to all servers matching the mask.
    my ($amnt, $matches_me) = 0;
    foreach ($pool->lookup_server_mask($mask)) {

        # it's me!
        $matches_me++, next if $_ == $me;

        # don't send to servers who haven't received my burst.
        next unless $_->{i_sent_burst};

        # don't send to the server we got it from.
        next if $_ == $server;

        $amnt++ if $_->forward($e_name => @args);
    }

    return ($amnt, !$matches_me) if wantarray;
    return !$matches_me;
}

# reply to the connection that sent this message
sub reply {
    my $msg = shift;
    return if !$msg->{real_message};
    $msg->source->send(@_);
}

# reply with a standard reply (servers have none)
sub reply_std {
    my $msg = shift;
    my $source = $msg->source or return;
    return if !$source->can('sendstd');
    $source->sendstd(@_);
}

sub reply_note { shift->reply_std('NOTE', @_) }
sub reply_warn { shift->reply_std('WARN', @_) }
sub reply_fail { shift->reply_std('FAIL', @_) }

$mod
