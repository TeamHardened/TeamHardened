#!/bin/sh
# Gives the database user the password now in its secret file, after that
# file was replaced (README.md, "Replacing the database password").
#
# MariaDB keeps its own copy of the user's password, set from db_password
# only when the database is first created: a new db_password file alone
# locks WordPress out. Run this inside the db container, as root, from stdin:
#
#   sudo -u ct-wordpress podman exec -i -u root wordpress-db-1 sh -s < set-db-password.sh
#
# As root there it logs in to MariaDB without a password, over the socket
# (mariadb/root-socket.sql). The new password is never an argument of a
# program, where the process list would show it: printf, which runs inside
# this shell, writes the statement into mariadb's stdin.
set -eu

# In an SQL string, a quote is written twice and a backslash is escaped.
new=$(sed -e 's/\\/\\\\/g' -e "s/'/''/g" /run/secrets/db_password)

printf "ALTER USER '%s'@'%%' IDENTIFIED BY '%s';\n" "$MARIADB_USER" "$new" \
    | mariadb --user=root

echo "The database user $MARIADB_USER now has the password in db_password."
echo "Restart the project, so every connection uses it."
