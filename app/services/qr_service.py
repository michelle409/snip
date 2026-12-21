import io
import boto3
from botocore.client import Config
import qrcode
import qrcode.image.svg
from ..core.config import MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY, QR_BUCKET, BASE_URL

s3_client = boto3.client(
    "s3",
    endpoint_url=MINIO_ENDPOINT,
    aws_access_key_id=MINIO_ACCESS_KEY,
    aws_secret_access_key=MINIO_SECRET_KEY,
    config=Config(signature_version="s3v4"),
    region_name="us-east-1",
)


def upload_qr(code: str, file_bytes: bytes, content_type: str, ext: str) -> str:
    """Upload a QR image to MinIO once. Returns the object key."""
    key = f"{code}.{ext}"
    s3_client.put_object(
        Bucket=QR_BUCKET,
        Key=key,
        Body=file_bytes,
        ContentType=content_type,
    )
    return key


def get_qr_bytes(code: str, ext: str) -> bytes:
    """Fetch a stored QR image from MinIO."""
    key = f"{code}.{ext}"
    obj = s3_client.get_object(Bucket=QR_BUCKET, Key=key)
    return obj["Body"].read()


def qr_exists_in_minio(code: str, ext: str) -> bool:
    key = f"{code}.{ext}"
    try:
        s3_client.head_object(Bucket=QR_BUCKET, Key=key)
        return True
    except Exception:
        return False


def generate_and_store_qr(code: str) -> None:
    """Generate the QR for this short link ONCE (at creation time) and upload
    both PNG and SVG versions to MinIO. qr_png/qr_svg just fetch afterwards."""
    short_url = f"{BASE_URL}/{code}"

    png_buf = io.BytesIO()
    qrcode.make(short_url).save(png_buf, format="PNG")
    png_buf.seek(0)
    upload_qr(code, png_buf.read(), "image/png", "png")

    svg_factory = qrcode.image.svg.SvgImage
    svg_buf = io.BytesIO()
    qrcode.make(short_url, image_factory=svg_factory).save(svg_buf)
    svg_buf.seek(0)
    upload_qr(code, svg_buf.read(), "image/svg+xml", "svg")
