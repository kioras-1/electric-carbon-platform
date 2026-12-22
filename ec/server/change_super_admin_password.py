#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
超级管理员密码修改脚本
仅用于修改超级管理员密码，需要在服务器端直接运行
"""

import json
import os
import sys
import argparse
from werkzeug.security import generate_password_hash

SERVER_ROOT = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SERVER_ROOT)
CONFIG_FILE = os.getenv('EC_CONFIG_FILE', os.path.join(PROJECT_ROOT, 'config', 'app-config.json'))
DEFAULT_USERS_DB_FILE = os.path.join(SERVER_ROOT, 'data', 'users.json')


def resolve_users_file(explicit_path=None):
    """解析后端实际使用的 users.json 路径。"""
    if explicit_path:
        return os.path.abspath(explicit_path)

    data_dir = os.getenv('DATA_DIR')
    if not data_dir and os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                config = json.load(f)
            data_dir = config.get('storage', {}).get('data_dir')
        except Exception as e:
            print(f"警告：读取配置失败，将使用默认用户数据文件 - {e}")

    if data_dir:
        candidate = os.path.join(data_dir, 'users.json')
        if os.path.exists(candidate):
            return os.path.abspath(candidate)
        print(f"警告：配置中的用户数据文件不存在：{candidate}")

    return DEFAULT_USERS_DB_FILE


def load_users(users_file):
    """加载用户数据"""
    try:
        with open(users_file, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f"错误：无法加载用户数据 - {e}")
        sys.exit(1)


def save_users(users_file, users_db):
    """保存用户数据"""
    try:
        with open(users_file, 'w', encoding='utf-8') as f:
            json.dump(users_db, f, ensure_ascii=False, indent=2)
        print("OK: 密码已成功更新")
    except Exception as e:
        print(f"错误：无法保存用户数据 - {e}")
        sys.exit(1)


def get_super_admins(users_db):
    return [
        (email, user)
        for email, user in users_db.items()
        if user.get('is_super_admin', False)
    ]


def update_admin_password(users_file, email, new_password):
    if len(new_password) < 6:
        raise ValueError("密码长度至少6个字符")

    users_db = load_users(str(users_file))
    super_admins = get_super_admins(users_db)
    super_admin_emails = {item_email for item_email, _ in super_admins}

    target_email = (email or '').strip().lower()
    if not target_email:
        if len(super_admins) != 1:
            raise ValueError("存在多个超级管理员，请使用 --email 指定账号")
        target_email = super_admins[0][0]

    if target_email not in users_db or target_email not in super_admin_emails:
        raise ValueError(f"未找到超级管理员账号：{target_email}")

    users_db[target_email]['password'] = generate_password_hash(new_password)
    save_users(str(users_file), users_db)
    return target_email


def change_super_admin_password():
    """修改超级管理员密码"""
    print("=" * 50)
    print("超级管理员密码修改工具")
    print("=" * 50)

    users_file = resolve_users_file()
    print(f"用户数据文件：{users_file}")
    
    # 加载用户数据
    users_db = load_users(users_file)
    
    # 查找超级管理员
    super_admins = get_super_admins(users_db)
    
    if not super_admins:
        print("错误：未找到超级管理员账号")
        sys.exit(1)
    
    # 显示超级管理员列表
    print("\n找到以下超级管理员账号：")
    for idx, (email, user) in enumerate(super_admins, 1):
        print(f"{idx}. {email} - {user.get('username', '未命名')}")
    
    # 选择要修改的账号
    if len(super_admins) == 1:
        target_email, target_user = super_admins[0]
        print(f"\n将修改账号：{target_email}")
    else:
        try:
            choice = int(input(f"\n请选择要修改的账号 (1-{len(super_admins)}): "))
            if 1 <= choice <= len(super_admins):
                target_email, target_user = super_admins[choice - 1]
            else:
                print("错误：无效的选择")
                sys.exit(1)
        except ValueError:
            print("错误：请输入有效的数字")
            sys.exit(1)
    
    # 输入新密码
    print("\n注意：")
    print("- 密码长度至少6个字符")
    print("- 建议使用字母、数字和特殊字符的组合")
    
    while True:
        new_password = input("\n请输入新密码: ").strip()
        
        if len(new_password) < 6:
            print("错误：密码长度至少6个字符")
            continue
        
        confirm_password = input("请再次输入新密码: ").strip()
        
        if new_password != confirm_password:
            print("错误：两次输入的密码不一致")
            continue
        
        break
    
    # 确认修改
    confirm = input(f"\n确定要修改账号 {target_email} 的密码吗？(y/n): ").strip().lower()
    if confirm != 'y':
        print("操作已取消")
        sys.exit(0)
    
    # 更新密码
    target_user['password'] = generate_password_hash(new_password)
    save_users(users_file, users_db)
    
    print(f"\nOK: 账号 {target_email} 的密码已成功修改")
    print("请妥善保管新密码")


def parse_args():
    parser = argparse.ArgumentParser(description='修改超级管理员密码')
    parser.add_argument('--email', help='超级管理员邮箱；只有一个超级管理员时可省略')
    parser.add_argument('--password', help='新密码；省略时进入交互模式')
    parser.add_argument('--users-file', help='显式指定 users.json 路径')
    return parser.parse_args()

if __name__ == '__main__':
    try:
        args = parse_args()
        if args.password:
            users_file = resolve_users_file(args.users_file)
            print(f"用户数据文件：{users_file}")
            changed_email = update_admin_password(users_file, args.email, args.password)
            print(f"OK: 账号 {changed_email} 的密码已成功修改")
        else:
            change_super_admin_password()
    except KeyboardInterrupt:
        print("\n\n操作已取消")
        sys.exit(0)
    except ValueError as e:
        print(f"\n错误：{e}")
        sys.exit(1)
    except Exception as e:
        print(f"\n错误：{e}")
        sys.exit(1)
