#!/usr/bin/env bash
# Keeps a security group's HTTPS rules equal to Cloudflare's published IP ranges (ADR 5).
#
#   deploy/scripts/cloudflare-ips-sg.sh <security-group-id> [--apply]
#
# Compares the group's inbound TCP 443 rules with https://www.cloudflare.com/ips-v4 and ips-v6 and prints what
# differs. Without --apply it changes nothing. With --apply it authorizes the missing ranges and revokes the stale
# ones, any TCP 443/443 rule from an address range Cloudflare does not publish included. Rules that open 443 more
# broadly (all traffic, or a port range around 443) are reported as "broad" and counted, never revoked: they are
# removed by hand. Rules on other ports, and rules that reference a prefix list or another group, are left alone.
# Both lists are downloaded and checked, and the current rules read, before anything changes.
#
# Needs bash, curl and the AWS CLI v2, with credentials allowed to describe, authorize and revoke ingress rules on
# that group, and its region (AWS_REGION or the CLI profile). See docs/runbook-production-host.md.
set -euo pipefail

usage() {
    echo "usage: $0 <security-group-id> [--apply]" >&2
    exit 2
}

group_id=''
apply=false
for argument in "$@"; do
    case "$argument" in
        --apply) apply=true ;;
        sg-*) [ -z "$group_id" ] || usage; group_id="$argument" ;;
        *) usage ;;
    esac
done
[ -n "$group_id" ] || usage

description='Cloudflare'

# One range per line, sorted. Refuses anything that does not look like a CIDR range, and an empty or short list, so
# a failed download can't revoke every rule
cloudflare_ranges() {
    local family="$1" pattern="$2" ranges
    ranges="$(curl --fail --silent --show-error --max-time 20 "https://www.cloudflare.com/ips-$family" | tr -d '\r')"
    ranges="$(printf '%s\n' "$ranges" | sed '/^[[:space:]]*$/d' | sort -u)"
    if printf '%s\n' "$ranges" | grep -Evq "$pattern"; then
        echo "Cloudflare's ips-$family list holds something other than CIDR ranges; nothing changed" >&2
        exit 1
    fi
    if [ "$(printf '%s\n' "$ranges" | grep -c .)" -lt 5 ]; then
        echo "Cloudflare's ips-$family list has fewer than 5 ranges; nothing changed" >&2
        exit 1
    fi
    printf '%s\n' "$ranges"
}

# "rule-id cidr" per line, for the group's inbound TCP 443/443 rules of one family
current_rules() {
    local field="$1"
    aws ec2 describe-security-group-rules \
        --filters "Name=group-id,Values=$group_id" \
        --query "SecurityGroupRules[?IsEgress==\`false\` && IpProtocol=='tcp' && FromPort==\`443\` && ToPort==\`443\` && $field!=\`null\`].[SecurityGroupRuleId,$field]" \
        --output text | tr -d '\r' | sed '/^[[:space:]]*$/d'
}

# "rule-id protocol from to cidr" per line, for inbound rules from an address range that open 443 more broadly than
# TCP 443/443: all traffic, or a TCP range around 443. Reported only: removing them is a decision for a person
broad_rules() {
    aws ec2 describe-security-group-rules \
        --filters "Name=group-id,Values=$group_id" \
        --query "SecurityGroupRules[?IsEgress==\`false\` && (CidrIpv4!=\`null\` || CidrIpv6!=\`null\`) && (IpProtocol=='-1' || (IpProtocol=='tcp' && FromPort<=\`443\` && ToPort>=\`443\` && !(FromPort==\`443\` && ToPort==\`443\`)))].[SecurityGroupRuleId,IpProtocol,FromPort,ToPort,CidrIpv4 || CidrIpv6]" \
        --output text | tr -d '\r' | sed '/^[[:space:]]*$/d'
}

# Everything is downloaded, validated and read before anything changes, so a bad list leaves the group untouched
v4_pattern='^[0-9]{1,3}(\.[0-9]{1,3}){3}/[0-9]{1,2}$'
v6_pattern='^[0-9a-fA-F:]+/[0-9]{1,3}$'
wanted_v4="$(cloudflare_ranges v4 "$v4_pattern")"
wanted_v6="$(cloudflare_ranges v6 "$v6_pattern")"
rules_v4="$(current_rules CidrIpv4)"
rules_v6="$(current_rules CidrIpv6)"
broad="$(broad_rules)"

changes=0

# Prints the differences of one family as "missing|stale family cidr" lines
plan_family() {
    local family="$1" wanted="$2" rules="$3" have
    have="$(printf '%s\n' "$rules" | awk 'NF { print $2 }' | sort -u)"
    comm -23 <(printf '%s\n' "$wanted") <(printf '%s\n' "$have") | sed '/^$/d' | awk -v f="$family" '{ print "missing", f, $1 }'
    comm -13 <(printf '%s\n' "$wanted") <(printf '%s\n' "$have") | sed '/^$/d' | awk -v f="$family" '{ print "stale", f, $1 }'
}

plan="$(plan_family v4 "$wanted_v4" "$rules_v4"; plan_family v6 "$wanted_v6" "$rules_v6")"

while read -r kind family cidr; do
    [ -n "$kind" ] || continue
    printf '%-8s %s  %s\n' "$kind" "$family" "$cidr"
    changes=$((changes + 1))
done <<< "$plan"

broad_count=0
while read -r rule_id protocol from_port to_port cidr; do
    [ -n "$rule_id" ] || continue
    echo "broad    $cidr  protocol $protocol ports $from_port-$to_port ($rule_id): remove it by hand"
    broad_count=$((broad_count + 1))
done <<< "$broad"

if $apply; then
    while read -r kind family cidr; do
        [ -n "$kind" ] || continue
        if [ "$family" = v4 ]; then
            range_key=IpRanges cidr_key=CidrIp rules="$rules_v4"
        else
            range_key=Ipv6Ranges cidr_key=CidrIpv6 rules="$rules_v6"
        fi
        if [ "$kind" = missing ]; then
            aws ec2 authorize-security-group-ingress --group-id "$group_id" \
                --ip-permissions "IpProtocol=tcp,FromPort=443,ToPort=443,$range_key=[{$cidr_key=$cidr,Description=$description}]" \
                > /dev/null
        else
            for rule_id in $(printf '%s\n' "$rules" | awk -v cidr="$cidr" '$2 == cidr { print $1 }'); do
                aws ec2 revoke-security-group-ingress --group-id "$group_id" --security-group-rule-ids "$rule_id" \
                    > /dev/null
            done
        fi
    done <<< "$plan"
fi

if [ "$changes" -eq 0 ] && [ "$broad_count" -eq 0 ]; then
    echo "$group_id already matches Cloudflare's ranges on port 443"
    exit 0
fi
if [ "$changes" -gt 0 ]; then
    if $apply; then
        echo "$group_id: $changes rule(s) changed"
    else
        echo "$group_id: $changes rule(s) differ; run again with --apply to change them"
    fi
fi
if [ "$broad_count" -gt 0 ]; then
    echo "$group_id: $broad_count broad rule(s) also open 443; --apply never removes them, remove them by hand"
fi
