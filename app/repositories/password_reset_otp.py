from datetime import datetime, timezone

from app.db.database import password_reset_otps_collection


class PasswordResetOtpRepository:
    async def save(self, email: str, otp_hash: str, expires_at):
        await password_reset_otps_collection.delete_many(
            {"expires_at": {"$lte": datetime.now(timezone.utc)}}
        )
        await password_reset_otps_collection.replace_one(
            {"email": email},
            {
                "email": email,
                "otp_hash": otp_hash,
                "expires_at": expires_at,
            },
            upsert=True,
        )

    async def get_by_email(self, email: str):
        return await password_reset_otps_collection.find_one(
            {"email": email}
        )

    async def delete_by_email(self, email: str):
        return await password_reset_otps_collection.delete_one(
            {"email": email}
        )
