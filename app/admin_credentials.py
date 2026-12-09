"""Generate administrator password-hash configuration interactively."""
import getpass
import json
import sys
from app.maintenance import password_hash


def main():
    print('Administrator username: ',end='',file=sys.stderr,flush=True)
    name=input().strip()
    password=getpass.getpass('Password (at least 12 characters): ')
    repeat=getpass.getpass('Repeat password: ')
    if not name or len(name)>80 or len(password)<12 or password!=repeat:
        print('Invalid username or password.',file=sys.stderr)
        return 1
    print(json.dumps({name:{'password_hash':password_hash(password)}}))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
