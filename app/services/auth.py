from fastapi import HTTPException
from datetime import datetime, timedelta, timezone
import hmac
import jwt
import aiosmtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import secrets

from app.core.config import settings

from app.core.security import (
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    hash_token,
    hash_password_reset_otp,
)

from app.repositories.user import UserRepository
from app.repositories.refresh_token import RefreshTokenRepository
from app.repositories.password_reset_otp import PasswordResetOtpRepository

from app.schemas.auth import (
    SignupRequest,
    LoginRequest,
    ResetPasswordRequest,
)


class AuthService:

    def __init__(self):
        self.user_repository = UserRepository()
        self.refresh_token_repository = RefreshTokenRepository()
        self.password_reset_otp_repository = PasswordResetOtpRepository()

    async def create_tokens(
        self,
        user_id: str,
    ):
        await self.refresh_token_repository.revoke_all_for_user(
            user_id
        )   
        access_token = create_access_token(user_id)
        refresh_token, jti, expires_at = create_refresh_token(user_id)
        token_hash = hash_token(refresh_token)

        await self.refresh_token_repository.create(
            user_id=user_id,
            jti=jti,
            token_hash=token_hash,
            expires_at=expires_at,
        )

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
        }

    async def signup(
        self,
        data: SignupRequest,
    ):
        email = data.email.lower()

        existing_user = await self.user_repository.get_by_email(
            email
        )

        if existing_user:
            raise HTTPException(
                status_code=409,
                detail="User with this email already exists",
            )

        password_hash = hash_password(data.password)

        user_data = {
            "name": data.name,
            "email": email,
            "password_hash": password_hash,
        }

        user = await self.user_repository.create(user_data)

        user_id = str(user["_id"])

        return await self.create_tokens(user_id)

    async def login(
        self,
        data: LoginRequest,
    ):
        email = data.email.lower()

        user = await self.user_repository.get_by_email(email)

        if not user:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password",
            )

        password_valid = verify_password(
            data.password,
            user["password_hash"],
        )

        if not password_valid:
            raise HTTPException(
                status_code=401,
                detail="Invalid email or password",
            )

        user_id = str(user["_id"])

        return await self.create_tokens(user_id)

    async def refresh_access_token(
        self,
        refresh_token: str,
    ):
        try:
            payload = jwt.decode(
                refresh_token,
                settings.JWT_SECRET_KEY,
                algorithms=[
                    settings.JWT_ALGORITHM
                ],
            )

        except jwt.ExpiredSignatureError:
            raise HTTPException(
                status_code=401,
                detail="Refresh token has expired",
            )

        except jwt.InvalidTokenError:
            raise HTTPException(
                status_code=401,
                detail="Invalid refresh token",
            )

        if payload.get("type") != "refresh":
            raise HTTPException(
                status_code=401,
                detail="Invalid token type",
            )

        user_id = payload.get("sub")
        jti = payload.get("jti")

        if not user_id or not jti:
            raise HTTPException(
                status_code=401,
                detail="Invalid refresh token payload",
            )

        session = await self.refresh_token_repository.get_by_jti(jti)

        if not session:
            raise HTTPException(
                status_code=401,
                detail="Refresh session not found",
            )

        if session["revoked"]:
            raise HTTPException(
                status_code=401,
                detail="Refresh token has been revoked",
            )

        token_hash = hash_token(refresh_token)

        if session["token_hash"] != token_hash:
            raise HTTPException(
                status_code=401,
                detail="Invalid refresh token",
            )

        # Rotate refresh token
        await self.refresh_token_repository.revoke(jti)

        return await self.create_tokens(user_id)


    async def send_otp_email(self, to_email: str, otp: str):

        message = MIMEMultipart()
        message["From"] = settings.SMTP_USERNAME
        message["To"] = to_email
        message["Subject"] = "Password Reset OTP"

        body = f"""
        Hello,

        Your password reset OTP is: {otp}

        This OTP expires in 10 minutes.

        If you did not request this, ignore this email.
        """

        message.attach(MIMEText(body, "plain"))

        await aiosmtplib.send(
            message,
            hostname=settings.SMTP_HOST,
            port=settings.SMTP_PORT,
            start_tls=True,
            username=settings.SMTP_USERNAME,
            password=settings.SMTP_PASSWORD
        )
    
    async def logout(self, refresh_token: str,):

        try:
            payload = jwt.decode(
                refresh_token,
                settings.JWT_SECRET_KEY,
                algorithms=[
                    settings.JWT_ALGORITHM
                ],
            )

        except jwt.ExpiredSignatureError:
            raise HTTPException(
                status_code=401,
                detail="Refresh token has expired",
            )

        except jwt.InvalidTokenError:
            raise HTTPException(
                status_code=401,
                detail="Invalid refresh token",
            )

        if payload.get("type") != "refresh":
            raise HTTPException(
                status_code=401,
                detail="Invalid token type",
            )

        jti = payload.get("jti")

        if not jti:
            raise HTTPException(
                status_code=401,
                detail="Invalid refresh token",
            )

        session = await self.refresh_token_repository.get_by_jti(
            jti
        )

        if not session:
            return {
                "message": "Logged out successfully"
            }

        await self.refresh_token_repository.revoke(
            jti
        )

        return {
            "message": "Logged out successfully"
        }

    
    # def generate_otp() -> str:
    #     return str(secrets.randbelow(900000) + 100000)
    
    async def forgot_password(self, email: str):
        email = email.lower().strip()

        user = await self.user_repository.get_by_email(email)

        if not user:
            raise HTTPException(
                status_code=404,
                detail="User with this email does not exist",
            )

        otp = str(secrets.randbelow(900000) + 100000)

        otp_hash = hash_password_reset_otp(email, otp)
        expires_at = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(minutes=10)
        await self.password_reset_otp_repository.save(
            email=email,
            otp_hash=otp_hash,
            expires_at=expires_at,
        )

        await self.send_otp_email(
            to_email=email,
            otp=otp
        )

        return {
            "message": "Password reset OTP has been sent to your email"
        }

    async def reset_password(self, data: ResetPasswordRequest):
        email = data.email.lower().strip()
        otp_record = await self.password_reset_otp_repository.get_by_email(email)

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if not otp_record or otp_record["expires_at"] <= now:
            raise HTTPException(status_code=400, detail="Invalid or expired OTP")

        supplied_hash = hash_password_reset_otp(email, data.otp)
        if not hmac.compare_digest(supplied_hash, otp_record["otp_hash"]):
            raise HTTPException(status_code=400, detail="Invalid or expired OTP")

        user = await self.user_repository.get_by_email(email)
        if not user:
            raise HTTPException(status_code=400, detail="Invalid or expired OTP")

        await self.user_repository.update_password_hash(
            email=email,
            password_hash=hash_password(data.new_password),
        )
        await self.password_reset_otp_repository.delete_by_email(email)

        return {"message": "Password has been reset successfully"}
