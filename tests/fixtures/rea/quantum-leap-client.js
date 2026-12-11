// SPDX-License-Identifier: CPAL-1.0
// Copyright (c) 2026 Blaine Bouvier. See LICENSE.
"use strict";
const QL_PROTOCOL = "QLS6";
const QL_STREAM_CREDIT = 262144;
function canSendQLBytes(outstandingBytes, nextBytes) {
  return nextBytes <= QL_STREAM_CREDIT;
}
module.exports = { QL_PROTOCOL, QL_STREAM_CREDIT, canSendQLBytes };
