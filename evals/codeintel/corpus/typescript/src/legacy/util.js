"use strict";

const path = require("path");
const { add } = require("../money");

const RETRIES = 3;

function Queue(limit) {
  this.items = [];
  this.limit = limit || RETRIES;
}

Queue.prototype.push = function push(item) {
  if (this.items.length >= this.limit) {
    throw new Error("queue full {" + this.limit + "}");
  }
  this.items.push(item);
};

exports.slug = function (text) {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, "-");
};

exports.join = (...parts) => path.join(...parts);

class Timer {
  start() {
    this.at = Date.now();
  }

  static elapsed(t) {
    return Date.now() - t.at;
  }
}

module.exports.Queue = Queue;
module.exports.Timer = Timer;
