import "i18next";

declare module "i18next" {
  interface CustomTypeOptions {
    // `t` is handed to helpers typed `(key, options) => string`, the kit's
    // among them, which i18next 27's stricter `t` no longer fits. Initiative
    // sets the same, and the kit is written to it.
    strictInterpolationChecks: false;
  }
}
