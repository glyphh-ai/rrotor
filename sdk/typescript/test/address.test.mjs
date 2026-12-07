// The address: a rrotor is one the person hosts, so it is given (the option, else the environment) and never assumed.
// With none, a client is refused when it is made; and the source names no address of Glyphh's, nor a local default.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import * as sdk from "../dist/index.js";

const { Ada, AdaError, ConfigError, Runtime } = sdk;
const NAMES = ["GLYPHH_ADA_URL", "GLYPHH_RUNTIME_URL", "RROTOR_URL", "GLYPHH_API_KEY", "GLYPHH_RUNTIME_KEY", "RROTOR_TOKEN"];
const none = () => {
  for (const name of NAMES) delete process.env[name];
};
const refused = (client, names) => (e) => {
  assert.ok(e instanceof ConfigError && e instanceof AdaError);
  assert.deepEqual([e.name, e.code], ["ConfigError", "E_CONFIG"]);
  assert.ok(e.message.includes(`new ${client}({ url:`), e.message);
  for (const name of names) assert.ok(e.message.includes(name), `${name}: ${e.message}`);
  assert.match(e.message, /no default address/);
  return true;
};

test("an Ada with no address is refused when it is made, saying how to give one", () => {
  none();
  assert.throws(() => new Ada(), refused("Ada", ["RROTOR_URL", "GLYPHH_ADA_URL", "GLYPHH_RUNTIME_URL"]));
  assert.throws(() => new Ada({ key: "k" }), ConfigError); // with a key too: the address is asked for first
  assert.throws(() => new Ada({ url: "  ", key: "k" }), ConfigError);
  process.env.RROTOR_URL = "";
  assert.throws(() => new Ada({ key: "k" }), ConfigError);
});

test("a Runtime with no address is refused when it is made, saying how to give one", () => {
  none();
  assert.throws(() => new Runtime(), refused("Runtime", ["RROTOR_URL"]));
  assert.throws(() => new Runtime({ token: "t" }), ConfigError);
  assert.throws(() => new Runtime({ url: "", token: "t" }), ConfigError);
  // Ada's own names are not a Runtime's
  process.env.GLYPHH_ADA_URL = "https://ada.example.com";
  process.env.GLYPHH_RUNTIME_URL = "https://old.example.com";
  assert.throws(() => new Runtime({ token: "t" }), (e) => e instanceof ConfigError && !e.message.includes("GLYPHH_ADA_URL"));
});

test("Ada takes its address from the option, then RROTOR_URL, GLYPHH_ADA_URL, GLYPHH_RUNTIME_URL", () => {
  none();
  process.env.GLYPHH_RUNTIME_URL = "https://old.example.com//";
  assert.equal(new Ada({ key: "k" }).url, "https://old.example.com");
  process.env.GLYPHH_ADA_URL = "http://ada.example.com:8080/";
  assert.equal(new Ada({ key: "k" }).url, "http://ada.example.com:8080");
  process.env.RROTOR_URL = "https://rrotor.example.com/";
  assert.equal(new Ada({ key: "k" }).url, "https://rrotor.example.com");
  assert.equal(new Ada({ url: "https://given.example.com/", key: "k" }).url, "https://given.example.com");
});

test("Runtime takes its address from the option, then RROTOR_URL", () => {
  none();
  process.env.RROTOR_URL = "https://rrotor.example.com/";
  const rt = new Runtime({ token: "t" });
  assert.equal(rt.url, "https://rrotor.example.com");
  assert.equal(rt.ada.url, rt.url);
  assert.equal(new Runtime({ url: "https://given.example.com/", token: "t" }).url, "https://given.example.com");
});

test("the source names no address: none of Glyphh's, no local default, no default constant", () => {
  const source = readFileSync(new URL("../src/index.ts", import.meta.url), "utf8");
  for (const gone of ["ada.glyphh.ai", "api.glyphh.ai", "platform.glyphh.ai", "glyphh.app", "127.0.0.1:7777", "localhost"]) {
    assert.ok(!source.includes(gone), gone);
  }
  assert.equal("DEFAULT_URL" in sdk, false);
  assert.equal("DEFAULT_RUNTIME_URL" in sdk, false);
});
