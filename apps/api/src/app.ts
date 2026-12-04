import "reflect-metadata";
import { Module, type INestApplication } from "@nestjs/common";
import { APP_GUARD, NestFactory } from "@nestjs/core";
import { AuthGuard, Db } from "./common.ts";
import { CatalogController } from "./catalog.controller.ts";
import { DesignsController } from "./designs.controller.ts";
import { ProductionController } from "./production.controller.ts";
import { MarketplaceController } from "./marketplace.controller.ts";
import { BillingController } from "./billing.controller.ts";

@Module({
  controllers: [CatalogController, DesignsController, ProductionController, MarketplaceController, BillingController],
  providers: [Db, { provide: APP_GUARD, useClass: AuthGuard }],
})
export class AppModule {}

export async function createApp(): Promise<INestApplication> {
  const app = await NestFactory.create(AppModule, { logger: ["error", "warn"] });
  app.enableShutdownHooks();
  return app;
}
