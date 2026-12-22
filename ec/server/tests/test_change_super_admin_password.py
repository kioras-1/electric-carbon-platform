import json
import sys
import tempfile
import unittest
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

SERVER_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_ROOT))

import change_super_admin_password as password_tool


class ChangeSuperAdminPasswordTests(unittest.TestCase):
    def test_updates_selected_super_admin_password(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            users_file = Path(temp_dir) / "users.json"
            users_file.write_text(
                json.dumps(
                    {
                        "admin@example.com": {
                            "email": "admin@example.com",
                            "username": "管理员",
                            "role": "admin",
                            "is_super_admin": True,
                            "status": "approved",
                            "password": generate_password_hash("oldpass123"),
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            changed_email = password_tool.update_admin_password(
                users_file, "admin@example.com", "admin123"
            )

            users = json.loads(users_file.read_text(encoding="utf-8"))
            self.assertEqual(changed_email, "admin@example.com")
            self.assertTrue(
                check_password_hash(users["admin@example.com"]["password"], "admin123")
            )


if __name__ == "__main__":
    unittest.main()
