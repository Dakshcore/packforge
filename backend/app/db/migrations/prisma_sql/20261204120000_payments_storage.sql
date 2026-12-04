-- AlterTable
ALTER TABLE "Org" ADD COLUMN     "subscriptionProvider" TEXT,
ADD COLUMN     "subscriptionRef" TEXT;

-- AlterTable
ALTER TABLE "Export" ADD COLUMN     "storageKey" TEXT;

-- CreateTable
CREATE TABLE "WebhookEvent" (
    "seq" SERIAL NOT NULL,
    "provider" TEXT NOT NULL,
    "eventId" TEXT NOT NULL,
    "type" TEXT NOT NULL,
    "orgId" TEXT,
    "paymentRef" TEXT,
    "outcome" TEXT NOT NULL,
    "detail" JSONB,
    "receivedAt" TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT "WebhookEvent_pkey" PRIMARY KEY ("seq")
);

-- CreateIndex
CREATE UNIQUE INDEX "WebhookEvent_provider_eventId_key" ON "WebhookEvent"("provider", "eventId");

-- CreateIndex
CREATE UNIQUE INDEX "WebhookEvent_provider_paymentRef_key" ON "WebhookEvent"("provider", "paymentRef");

