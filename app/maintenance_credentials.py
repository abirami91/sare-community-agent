"""Prepare role-bound demo users without putting passwords in shell history."""
import getpass
import json
import sys

from app.telephone import DEFAULT_ROLES, assignment
from app.maintenance import ALL_TEAMS, password_hash


def prompt(label):
    print(label, end='', file=sys.stderr, flush=True)
    return input().strip()


def main():
    roles = sorted(set(DEFAULT_ROLES.values()) | {assignment(category) for category in DEFAULT_ROLES} | {ALL_TEAMS})
    print('Authorized role names: ' + ', '.join(roles), file=sys.stderr)
    accounts = {}
    while True:
        name = prompt('Username (blank to finish): ')
        if not name:
            break
        if len(name) > 80 or name in accounts:
            print('Username is too long or already used.', file=sys.stderr)
            continue
        role = prompt('Role (exactly as listed): ')
        if role not in roles:
            print('Unknown role.', file=sys.stderr)
            continue
        password = getpass.getpass('Password (at least 12 characters): ')
        repeat = getpass.getpass('Repeat password: ')
        if len(password) < 12 or password != repeat:
            print('Passwords do not match or are too short.', file=sys.stderr)
            continue
        accounts[name] = {'role': role, 'password_hash': password_hash(password)}
    if not accounts:
        print('No users created.', file=sys.stderr)
        return 1
    print(json.dumps(accounts, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
