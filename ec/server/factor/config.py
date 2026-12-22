"""Resolve standalone settings without importing either existing application."""
from dataclasses import dataclass
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    data_dir: Path
    runtime_dir: Path
    resource_dir: Path
    client_dir: Path
    boundary_id: str
    jobs_dir: Path | None = None

def load_settings(config_file=None):
    path = Path(config_file or os.environ.get('CARBON_FACTOR_CONFIG', ROOT/'config/default.json'))
    source = json.loads(path.read_text(encoding='utf-8'))
    host = os.environ.get('CARBON_FACTOR_HOST', source['host'])
    if host not in ('127.0.0.1', 'localhost', '::1'):
        raise ValueError('独立开发服务只允许绑定本机；迁移后使用 A2 身份权限适配器')
    try:port = int(os.environ.get('CARBON_FACTOR_PORT', source['port']))
    except (TypeError, ValueError) as error:raise ValueError('端口必须是整数') from error
    if not 1 <= port <= 65535:raise ValueError('端口范围为 1..65535')
    def resolve(name,env):
        value=Path(os.environ.get(env,source[name]))
        return (ROOT/value).resolve() if not value.is_absolute() else value.resolve()
    if source.get('contract_version')!='1.0':raise ValueError('配置契约版本不匹配')
    if source.get('boundary_id')!='simulation-generation-co2-v1':raise ValueError('首版核算口径不匹配')
    return Settings(host,port,resolve('data_dir','CARBON_FACTOR_DATA_DIR'),
                    resolve('runtime_dir','CARBON_FACTOR_RUNTIME_DIR'),ROOT/'contracts',ROOT/'client',source['boundary_id'])
