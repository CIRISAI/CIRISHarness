// Returns the job's runtime credential as step outputs (see action.yml). Node's standard library only.
'use strict'

const crypto = require('crypto')
const fs = require('fs')
const os = require('os')

const token = process.env.ACTIONS_RUNTIME_TOKEN || ''
const url = process.env.ACTIONS_RESULTS_URL || ''
const outputs = process.env.GITHUB_OUTPUT || ''

function fail(message) {
  process.stdout.write(`::error::runtime-env: ${message}${os.EOL}`)
  process.exitCode = 1
}

function output(name, value) {
  // the file command's heredoc form, with a delimiter the value cannot contain
  const delimiter = `ghadelimiter_${crypto.randomUUID()}`
  if (name.includes(delimiter) || value.includes(delimiter)) {
    throw new Error('the value contains the delimiter')
  }
  fs.appendFileSync(outputs, `${name}<<${delimiter}${os.EOL}${value}${os.EOL}${delimiter}${os.EOL}`, 'utf8')
}

if (!outputs) {
  fail('GITHUB_OUTPUT is not set; this action runs as a workflow step')
} else if (/[\r\n]/.test(token) || /[\r\n]/.test(url)) {
  fail('the runtime credential holds a line break; nothing was written')
} else {
  // the mask first: nothing below may print the token before the runner knows to hide it
  if (token) {
    process.stdout.write(`::add-mask::${token}${os.EOL}`)
  }
  const present = Boolean(token && url)
  output('token', token)
  output('results_url', url)
  output('present', present ? 'true' : 'false')
  if (present) {
    process.stdout.write(`runtime-env: the runtime credential is in this step's outputs (results service ${new URL(url).origin})${os.EOL}`)
  } else {
    const missing = [token ? '' : 'ACTIONS_RUNTIME_TOKEN', url ? '' : 'ACTIONS_RESULTS_URL'].filter(Boolean).join(' and ')
    process.stdout.write(`::warning::runtime-env: the runner gave this action no ${missing}; the outputs are empty${os.EOL}`)
  }
}
