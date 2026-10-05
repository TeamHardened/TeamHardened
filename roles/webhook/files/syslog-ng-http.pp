#!/bin/bash
# This file is a placeholder. The actual syslog-ng-http.pp binary must be compiled
# on a Rocky Linux 10 or AlmaLinux 10 host with checkpolicy and policycoreutils installed.
#
# To generate syslog-ng-http.pp from syslog-ng-http.te, run on a Rocky/Alma 10 host:
#
#   checkmodule -M -m -o syslog-ng-http.mod syslog-ng-http.te
#   semodule_package -o syslog-ng-http.pp -m syslog-ng-http.mod
#
# Then copy the resulting syslog-ng-http.pp binary to this location in the repo
# and commit it. The Ansible webhook role will install it automatically.
#
# Reference: https://access.redhat.com/documentation/en-us/red_hat_enterprise_linux/9/html/using_selinux/creating-selinux-policies-for-applications_using-selinux
echo "ERROR: syslog-ng-http.pp placeholder — compile from syslog-ng-http.te first" >&2
exit 1
