"""Initialize a deployment administrator without copying development accounts."""
import getpass
import json
import os
from datetime import datetime
from pathlib import Path
from werkzeug.security import generate_password_hash

root = Path(__file__).resolve().parent
config_path = Path(os.getenv('EC_CONFIG_FILE', str(root / 'ec/config/app-config.json')))
config = json.loads(config_path.read_text(encoding='utf-8')) if config_path.exists() else {}
data_dir = Path(os.getenv('DATA_DIR') or config.get('storage', {}).get('data_dir') or root / 'ec/server/data')
target = data_dir / 'users.json'
if target.exists():
    raise SystemExit('users.json already exists; initialization refused to preserve existing accounts.')
email = input('Administrator email: ').strip().lower()
if '@' not in email or '.' not in email.rsplit('@', 1)[-1]:
    raise SystemExit('A valid email address is required.')
password = getpass.getpass('Administrator password (at least 12 characters): ')
if len(password) < 12 or password != getpass.getpass('Confirm password: '):
    raise SystemExit('Password too short or confirmation differs.')
data_dir.mkdir(parents=True, exist_ok=True)
now = datetime.now().isoformat()
user = dict(id='1', email=email, password=generate_password_hash(password, method='pbkdf2:sha256'),
            username='Administrator', role='admin', is_super_admin=True, status='approved',
            created_at=now, approved_at=now, approved_by=email)
with target.open('x', encoding='utf-8') as handle:
    json.dump({email: user}, handle, ensure_ascii=False, indent=2)
print('Administrator initialized. Start the application and sign in with your chosen credentials.')
