"""
认证API路由
提供简单的 token 认证
"""
import hashlib
import time
import secrets
from flask import request, jsonify

from . import auth_bp
from ..config import Config
from ..utils.logger import get_logger

logger = get_logger('mirofish.api.auth')

# 默认账号密码（可通过环境变量覆盖）
DEFAULT_USERNAME = Config.AUTH_USERNAME
DEFAULT_PASSWORD = Config.AUTH_PASSWORD

# 存储有效 token（生产环境建议用 Redis）
_valid_tokens = {}

TOKEN_TTL = 60 * 60 * 24 * 7  # 7天有效期


def _generate_token(username: str) -> str:
    """生成一个简单的 token"""
    raw = f"{username}:{time.time()}:{secrets.token_hex(16)}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def _verify_token(token: str) -> bool:
    """验证 token 是否有效"""
    if token not in _valid_tokens:
        return False
    data = _valid_tokens[token]
    if time.time() - data['created_at'] > TOKEN_TTL:
        del _valid_tokens[token]
        return False
    return True


@auth_bp.route('/login', methods=['POST'])
def login():
    """
    登录接口
    
    请求（JSON）：
        {
            "username": "admin",
            "password": "mirofish2024"
        }
    
    返回：
        {
            "success": true,
            "data": {
                "token": "xxx",
                "expires_in": 604800
            }
        }
    """
    try:
        data = request.get_json() or {}
        username = data.get('username', '').strip()
        password = data.get('password', '').strip()

        if not username or not password:
            return jsonify({
                "success": False,
                "error": "用户名和密码不能为空"
            }), 400

        if username != DEFAULT_USERNAME or password != DEFAULT_PASSWORD:
            logger.warning(f"登录失败: username={username}")
            return jsonify({
                "success": False,
                "error": "用户名或密码错误"
            }), 401

        token = _generate_token(username)
        _valid_tokens[token] = {
            'username': username,
            'created_at': time.time()
        }

        logger.info(f"登录成功: username={username}")

        return jsonify({
            "success": True,
            "data": {
                "token": token,
                "expires_in": TOKEN_TTL
            }
        })

    except Exception as e:
        logger.error(f"登录异常: {str(e)}")
        return jsonify({
            "success": False,
            "error": "服务器内部错误"
        }), 500


@auth_bp.route('/verify', methods=['POST'])
def verify_token():
    """
    验证 token 是否有效
    
    请求（JSON）：
        {
            "token": "xxx"
        }
    
    返回：
        {
            "success": true,
            "data": {
                "valid": true
            }
        }
    """
    try:
        data = request.get_json() or {}
        token = data.get('token', '').strip()

        if not token:
            return jsonify({
                "success": False,
                "error": "token 不能为空"
            }), 400

        valid = _verify_token(token)

        return jsonify({
            "success": True,
            "data": {
                "valid": valid
            }
        })

    except Exception as e:
        logger.error(f"验证 token 异常: {str(e)}")
        return jsonify({
            "success": False,
            "error": "服务器内部错误"
        }), 500


def require_auth():
    """
    验证请求中的 token，返回 None 表示认证通过
    
    用法：
        auth_error = require_auth()
        if auth_error:
            return auth_error
    """
    token = request.headers.get('Authorization', '')
    if token.startswith('Bearer '):
        token = token[7:]
    
    if not token:
        token = request.args.get('token', '')
        if not token:
            data = request.get_json(silent=True) or {}
            token = data.get('token', '')
    
    if not token:
        return jsonify({
            "success": False,
            "error": "未提供认证 token",
            "code": "UNAUTHORIZED"
        }), 401
    
    if not _verify_token(token):
        return jsonify({
            "success": False,
            "error": "token 无效或已过期",
            "code": "INVALID_TOKEN"
        }), 401
    
    return None
