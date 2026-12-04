// Export artifact storage on S3 or any S3-compatible store (B10, D67).
// Off unless S3_BUCKET is set; exports then carry their content inline only.
import { Injectable } from "@nestjs/common";
import { GetObjectCommand, PutObjectCommand, S3Client } from "@aws-sdk/client-s3";
import { getSignedUrl } from "@aws-sdk/s3-request-presigner";

const env = (name: string): string => (process.env[name] ?? "").trim();

@Injectable()
export class Storage {
  private readonly client: S3Client | null;
  private readonly bucket: string;
  private readonly ttl: number;

  constructor() {
    this.bucket = env("S3_BUCKET");
    this.ttl = Number(env("S3_URL_TTL_SECONDS") || 900);
    if (!this.bucket) { this.client = null; return; }
    const keyId = env("S3_ACCESS_KEY_ID"), secret = env("S3_SECRET_ACCESS_KEY");
    // Without explicit keys the SDK uses its default chain (instance role, AWS_* variables).
    this.client = new S3Client({
      region: env("S3_REGION") || "us-east-1",
      ...(env("S3_ENDPOINT") ? { endpoint: env("S3_ENDPOINT") } : {}),
      forcePathStyle: env("S3_FORCE_PATH_STYLE") === "true",
      ...(keyId && secret ? { credentials: { accessKeyId: keyId, secretAccessKey: secret } } : {}),
    });
  }

  get enabled(): boolean { return this.client !== null; }

  async put(key: string, body: Uint8Array, contentType: string): Promise<void> {
    if (!this.client) throw new Error("S3 storage is not configured (S3_BUCKET)");
    await this.client.send(new PutObjectCommand({ Bucket: this.bucket, Key: key, Body: body, ContentType: contentType }));
  }

  // Short-lived download link that saves under the original filename.
  async url(key: string, filename: string): Promise<{ url: string; expiresInSeconds: number }> {
    if (!this.client) throw new Error("S3 storage is not configured (S3_BUCKET)");
    const cmd = new GetObjectCommand({ Bucket: this.bucket, Key: key, ResponseContentDisposition: "attachment; filename=\"" + filename.replace(/"/g, "") + "\"" });
    return { url: await getSignedUrl(this.client, cmd, { expiresIn: this.ttl }), expiresInSeconds: this.ttl };
  }

  close(): void { this.client?.destroy(); }
}
