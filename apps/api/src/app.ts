import "reflect-metadata";
import { Module, type INestApplication } from "@nestjs/common";
import { APP_GUARD, HttpAdapterHost, NestFactory } from "@nestjs/core";
import { AuthGuard, Db } from "./common.ts";
import { CatalogController } from "./catalog.controller.ts";
import { DesignsController } from "./designs.controller.ts";
import { ProductionController } from "./production.controller.ts";
import { MarketplaceController } from "./marketplace.controller.ts";
import { BillingController } from "./billing.controller.ts";
import { PaymentsController } from "./payments.controller.ts";
import { JobsController } from "./jobs.controller.ts";
import { Jobs } from "./jobs.ts";
import { JobSocket } from "./jobs.socket.ts";
import { Storage } from "./storage.ts";
import { SentryFilter } from "./sentry.ts";

@Module({
  controllers: [CatalogController, DesignsController, ProductionController, MarketplaceController, BillingController, PaymentsController, JobsController],
  providers: [Db, Storage, Jobs, JobSocket, { provide: APP_GUARD, useClass: AuthGuard }],
})
export class AppModule {}

export async function createApp(): Promise<INestApplication> {
  // rawBody: payment webhooks verify their HMAC over the exact bytes received.
  const app = await NestFactory.create(AppModule, { logger: ["error", "warn"], rawBody: true });
  app.useGlobalFilters(new SentryFilter(app.get(HttpAdapterHost).httpAdapter));
  app.enableShutdownHooks();
  return app;
}
