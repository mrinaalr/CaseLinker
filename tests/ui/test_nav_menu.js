#!/usr/bin/env node
"use strict";

// The shared nav: on narrow screens a Menu button opens every page as a list. Enter and click open it,
// Escape and a click outside close it, and the current page is marked.
const assert = require("assert");
const fs = require("fs");
const path = require("path");

const script = fs.readFileSync(path.join(__dirname, "../../visualization/assets/v4.js"), "utf8");
const css = fs.readFileSync(path.join(__dirname, "../../visualization/assets/v4.css"), "utf8");

const host = { id: "cl-nav", innerHTML: "", className: "", classes: new Set(), getAttribute: () => "graph" };
host.classList = {
  toggle: (c, on) => (on ? host.classes.add(c) : host.classes.delete(c)),
  contains: (c) => host.classes.has(c),
};
const button = {
  inNav: true,
  attrs: { "aria-expanded": "false" },
  setAttribute(k, v) { this.attrs[k] = v; },
  focused: false,
  focus() { this.focused = true; },
  closest(sel) { return sel === ".cl-nav__menu" ? this : null; },
};
const navLink = { inNav: true, closest: () => null };    // any non-button part of the nav
const outside = { inNav: false, closest: () => null };   // anything outside the nav
host.querySelector = (sel) => (sel === ".cl-nav__menu" ? button : null);
host.contains = (node) => !!(node && node.inNav);

const handlers = {};
const document = {
  readyState: "complete",
  getElementById: (id) => (id === "cl-nav" ? host : null),
  addEventListener: (type, fn) => { (handlers[type] = handlers[type] || []).push(fn); },
  createElement: () => ({ style: {}, addEventListener() {} }),
  body: { appendChild() {} },
  head: { appendChild() {} },
};
new Function("window", "document", "location", "fetch", "URLSearchParams", "navigator", script)(
  {}, document, { hostname: "example.test", search: "" }, () => Promise.reject(new Error("no network")), URLSearchParams, {}
);

const click = (target) => handlers.click.forEach((fn) => fn({ target }));
const keydown = (key, target) => handlers.keydown.forEach((fn) => fn({ key, target }));
// A native <button> turns Enter into a click on itself. The stub models that for Enter on the Menu button.
const pressEnter = (target) => {
  keydown("Enter", target);
  if (target === button) click(target);
};
const isOpen = () => host.classes.has("is-open");
const expanded = () => button.attrs["aria-expanded"];

// The brace-matched @media block for a query, so assertions cannot run past its closing brace.
function mediaBlock(source, query) {
  const start = source.indexOf(`@media ${query} {`);
  assert.notStrictEqual(start, -1, `no @media ${query} block`);
  let depth = 0;
  for (let i = source.indexOf("{", start); i < source.length; i++) {
    if (source[i] === "{") depth++;
    else if (source[i] === "}" && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`unclosed @media ${query} block`);
}

(async () => {
  // Every page is in the list, and the page we are on is marked.
  const panel = host.innerHTML.match(/<nav class="cl-nav__panel"[\s\S]*?<\/nav>/)[0];
  assert.strictEqual((panel.match(/<a href=/g) || []).length, 9);
  assert.match(panel, /<a href="\/patterns" aria-current="page">Graph<\/a>/);
  assert.match(host.innerHTML, /<button type="button" class="cl-nav__menu" aria-expanded="false" aria-controls="cl-nav-menu">Menu<\/button>/);

  // Enter on the focused Menu button opens the list.
  assert.strictEqual(isOpen(), false);
  pressEnter(button);
  assert.strictEqual(expanded(), "true");
  assert(isOpen());

  // Escape closes it and returns focus to the button.
  button.focused = false;
  keydown("Escape", button);
  assert.strictEqual(expanded(), "false");
  assert(!isOpen());
  assert(button.focused);

  // Escape while closed does not steal focus.
  button.focused = false;
  keydown("Escape", button);
  assert(!button.focused);

  // Enter opens it again, and a mouse click on the button toggles it closed.
  pressEnter(button);
  assert(isOpen());
  click(button);
  assert.strictEqual(expanded(), "false");
  assert(!isOpen());

  // A click outside the nav closes an open menu, without moving focus.
  click(button);
  assert(isOpen());
  button.focused = false;
  click(outside);
  assert.strictEqual(expanded(), "false");
  assert(!isOpen());
  assert(!button.focused);

  // A click on a link inside the open nav leaves the menu alone.
  click(button);
  click(navLink);
  assert(isOpen());

  // The list is only shown on narrow screens: the link row and the menu button hide there,
  // and the 900px block is the only place they are switched on or off.
  const block = mediaBlock(css, "(max-width: 900px)");
  assert.match(block, /\.cl-nav__links, \.cl-nav__spacer \{ display: none; \}/);
  assert.match(block, /\.cl-nav__menu \{\s*display: inline-flex;/);
  assert.match(block, /\.cl-nav\.is-open \.cl-nav__panel \{ display: flex; \}/);
  const outsideBlock = css.replace(block, "");
  assert.match(outsideBlock, /\.cl-nav__menu, \.cl-nav__panel \{ display: none; \}/);
  assert(!/\.cl-nav__links, \.cl-nav__spacer \{ display: none; \}/.test(outsideBlock));
  console.log("nav menu: ok");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
