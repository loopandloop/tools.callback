#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: status_update
short_description: POST a task status update to a callback endpoint
description:
  - Builds a JSON payload from O(request_id), O(task_id), O(status) and O(comment)
    and sends it to O(url) as an unauthenticated POST request.
  - Set O(url), O(request_id) and O(task_id) once with C(module_defaults), then pass
    only O(status) and O(comment) in each task.
  - Redirects are not followed, because a redirected POST can lose its payload.
options:
  url:
    description: Endpoint that receives the update (http or https).
    type: str
    required: true
  request_id:
    description: Request identifier. Sent as a JSON string.
    type: str
    required: true
  task_id:
    description: Task identifier. Sent as a JSON string.
    type: str
    required: true
  status:
    description: Status to report. Sent exactly as written.
    type: str
    required: true
    choices: [Inprogress, Completed, Failed]
  comment:
    description: Free-text message.
    type: str
    default: ''
  timeout:
    description: Seconds to wait for each attempt.
    type: int
    default: 30
  retries:
    description:
      - Extra attempts after a connection error, timeout, HTTP 429 or HTTP 5xx.
      - Other HTTP errors are never retried.
      - After a timeout the server may already have processed the first request,
        so a retry can deliver the same update twice.
    type: int
    default: 0
  retry_delay:
    description: Seconds to wait between attempts.
    type: int
    default: 5
  validate_certs:
    description: Verify the TLS certificate of the endpoint.
    type: bool
    default: true
  use_proxy:
    description: Honour the proxy environment variables.
    type: bool
    default: true
  fail_on_error:
    description:
      - When V(true), the task fails if the update is not accepted.
      - When V(false), the task gives a warning and returns RV(success=false).
    type: bool
    default: true
author:
  - Bala Gokul
'''

EXAMPLES = r'''
- hosts: all
  module_defaults:
    status_update:
      url: "{{ callback_url }}"
      request_id: "{{ request_id }}"
      task_id: "{{ task_id }}"
  tasks:
    - name: Report progress
      status_update:
        status: Inprogress
        comment: Patching started
      delegate_to: localhost
      run_once: true
'''

RETURN = r'''
success:
  description: Whether the endpoint answered with a 2xx code.
  type: bool
  returned: always
status_code:
  description: HTTP status code, or -1 when no HTTP response was received.
  type: int
  returned: always
error_type:
  description: One of V(http), V(timeout), V(ssl), V(connection), or empty on success.
  type: str
  returned: always
response:
  description: Response body, parsed when it is JSON, otherwise text. Null when empty.
  type: raw
  returned: always
elapsed:
  description: Total seconds taken, including retries and delays.
  type: float
  returned: always
started_at:
  description: UTC start time.
  type: str
  returned: always
finished_at:
  description: UTC finish time.
  type: str
  returned: always
attempts:
  description: Number of requests sent.
  type: int
  returned: always
payload:
  description: Payload that was sent (or would be sent, in check mode).
  type: dict
  returned: always
'''

import json
import socket
import ssl
import time

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.common.text.converters import to_native, to_text
from ansible.module_utils.urls import open_url

try:
    from urllib.error import HTTPError
except ImportError:  # Python 2 targets
    from urllib2 import HTTPError


def utc_now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def parse_body(raw):
    """Return parsed JSON when possible, otherwise text, or None when empty."""
    text = to_text(raw or b'', errors='surrogate_or_replace').strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def read_error_body(err):
    try:
        return parse_body(err.read())
    except Exception:  # the body is optional, the HTTP code matters more
        return None


def classify(exc):
    """Map a transport exception to timeout / ssl / connection."""
    reason = getattr(exc, 'reason', exc)
    if isinstance(reason, socket.timeout) or 'timed out' in to_native(reason):
        return 'timeout'
    if isinstance(reason, ssl.SSLError) or 'certificate' in to_native(reason).lower():
        return 'ssl'
    return 'connection'


def send(params, body):
    """Send one request. Never raises for HTTP or network errors."""
    out = dict(success=False, status_code=-1, error_type='', response=None, msg='')
    try:
        resp = open_url(
            params['url'],
            data=body,
            method='POST',
            headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
            timeout=params['timeout'],
            validate_certs=params['validate_certs'],
            use_proxy=params['use_proxy'],
            follow_redirects='none',
            http_agent='ansible-status-update',
        )
        out['status_code'] = resp.getcode()
        out['response'] = parse_body(resp.read())
        out['success'] = 200 <= out['status_code'] < 300
        out['msg'] = 'Status update accepted (HTTP %d)' % out['status_code']
        if not out['success']:
            out['error_type'] = 'http'
            out['msg'] = 'Endpoint returned HTTP %d' % out['status_code']
    except HTTPError as e:
        out['status_code'] = e.code
        out['error_type'] = 'http'
        out['response'] = read_error_body(e)
        out['msg'] = 'Endpoint returned HTTP %d: %s' % (e.code, to_native(e.reason))
    except Exception as e:  # URLError, socket, ssl, http.client, bad URL
        out['status_code'] = -1
        out['error_type'] = classify(e)
        out['msg'] = 'No valid response from endpoint (%s): %s' % (
            out['error_type'], to_native(getattr(e, 'reason', e)))
    return out


def should_retry(result):
    if result['success'] or result['error_type'] == 'ssl':
        return False
    code = result['status_code']
    return code == -1 or code == 429 or code >= 500


def main():
    module = AnsibleModule(
        argument_spec=dict(
            url=dict(type='str', required=True),
            request_id=dict(type='str', required=True),
            task_id=dict(type='str', required=True),
            status=dict(type='str', required=True,
                        choices=['Inprogress', 'Completed', 'Failed']),
            comment=dict(type='str', default=''),
            timeout=dict(type='int', default=30),
            retries=dict(type='int', default=0),
            retry_delay=dict(type='int', default=5),
            validate_certs=dict(type='bool', default=True),
            use_proxy=dict(type='bool', default=True),
            fail_on_error=dict(type='bool', default=True),
        ),
        supports_check_mode=True,
    )
    params = module.params

    # Mistakes in the playbook always fail, whatever fail_on_error says.
    if not params['url'].lower().startswith(('http://', 'https://')):
        module.fail_json(msg='url must start with http:// or https://')
    for name in ('request_id', 'task_id'):
        if not params[name].strip():
            module.fail_json(msg='%s must not be empty' % name)
    if params['timeout'] < 1:
        module.fail_json(msg='timeout must be 1 or more')
    for name in ('retries', 'retry_delay'):
        if params[name] < 0:
            module.fail_json(msg='%s must be 0 or more' % name)

    payload = dict((k, params[k]) for k in ('request_id', 'task_id', 'status', 'comment'))

    if module.check_mode:
        now = utc_now()
        module.exit_json(
            changed=False, skipped=True, success=False, status_code=-1, error_type='',
            response=None, elapsed=0.0, started_at=now, finished_at=now, attempts=0,
            payload=payload, msg='Check mode: status update not sent')

    body = json.dumps(payload).encode('utf-8')
    started_at = utc_now()
    start = time.time()
    attempts = 0
    while True:
        attempts += 1
        result = send(params, body)
        if attempts > params['retries'] or not should_retry(result):
            break
        time.sleep(params['retry_delay'])

    result.update(
        changed=False,
        attempts=attempts,
        payload=payload,
        started_at=started_at,
        finished_at=utc_now(),
        elapsed=round(time.time() - start, 3),
    )

    if not result['success']:
        if params['fail_on_error']:
            module.fail_json(**result)
        module.warn('status_update: %s' % result['msg'])
    module.exit_json(**result)


if __name__ == '__main__':
    main()#!/usr/bin/python
# -*- coding: utf-8 -*-

from __future__ import absolute_import, division, print_function
__metaclass__ = type

DOCUMENTATION = r'''
---
module: status_update
short_description: POST a task status update to a callback endpoint
description:
  - Builds a JSON payload from O(request_id), O(task_id), O(status) and O(comment)
    and sends it to O(url) as an unauthenticated POST request.
  - Set O(url), O(request_id) and O(task_id) once with C(module_defaults), then pass
    only O(status) and O(comment) in each task.
  - Redirects are not followed, because a redirected POST can lose its payload.
options:
  url:
    description: Endpoint that receives the update (http or https).
    type: str
    required: true
  request_id:
    description: Request identifier. Sent as a JSON string.
    type: str
    required: true
  task_id:
    description: Task identifier. Sent as a JSON string.
    type: str
    required: true
  status:
    description: Status to report. Sent exactly as written.
    type: str
    required: true
    choices: [Inprogress, Completed, Failed]
  comment:
    description: Free-text message.
    type: str
    default: ''
  timeout:
    description: Seconds to wait for each attempt.
    type: int
    default: 30
  retries:
    description:
      - Extra attempts after a connection error, timeout, HTTP 429 or HTTP 5xx.
      - Other HTTP errors are never retried.
      - After a timeout the server may already have processed the first request,
        so a retry can deliver the same update twice.
    type: int
    default: 0
  retry_delay:
    description: Seconds to wait between attempts.
    type: int
    default: 5
  validate_certs:
    description: Verify the TLS certificate of the endpoint.
    type: bool
    default: true
  use_proxy:
    description: Honour the proxy environment variables.
    type: bool
    default: true
  fail_on_error:
    description:
      - When V(true), the task fails if the update is not accepted.
      - When V(false), the task gives a warning and returns RV(success=false).
    type: bool
    default: true
author:
  - Bala Gokul
'''

EXAMPLES = r'''
- hosts: all
  module_defaults:
    status_update:
      url: "{{ callback_url }}"
      request_id: "{{ request_id }}"
      task_id: "{{ task_id }}"
  tasks:
    - name: Report progress
      status_update:
        status: Inprogress
        comment: Patching started
      delegate_to: localhost
      run_once: true
'''

RETURN = r'''
success:
  description: Whether the endpoint answered with a 2xx code.
  type: bool
  returned: always
status_code:
  description: HTTP status code, or -1 when no HTTP response was received.
  type: int
  returned: always
error_type:
  description: One of V(http), V(timeout), V(ssl), V(connection), or empty on success.
  type: str
  returned: always
response:
  description: Response body, parsed when it is JSON, otherwise text. Null when empty.
  type: raw
  returned: always
elapsed:
  description: Total seconds taken, including retries and delays.
  type: float
  returned: always
started_at:
  description: UTC start time.
  type: str
  returned: always
finished_at:
  description: UTC finish time.
  type: str
  returned: always
attempts:
  description: Number of requests sent.
  type: int
  returned: always
payload:
  description: Payload that was sent (or would be sent, in check mode).
  type: dict
  returned: always
'''

import json
import socket
import ssl
import time

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.common.text.converters import to_native, to_text
from ansible.module_utils.urls import open_url

try:
    from urllib.error import HTTPError
except ImportError:  # Python 2 targets
    from urllib2 import HTTPError


def utc_now():
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def parse_body(raw):
    """Return parsed JSON when possible, otherwise text, or None when empty."""
    text = to_text(raw or b'', errors='surrogate_or_replace').strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text


def read_error_body(err):
    try:
        return parse_body(err.read())
    except Exception:  # the body is optional, the HTTP code matters more
        return None


def classify(exc):
    """Map a transport exception to timeout / ssl / connection."""
    reason = getattr(exc, 'reason', exc)
    if isinstance(reason, socket.timeout) or 'timed out' in to_native(reason):
        return 'timeout'
    if isinstance(reason, ssl.SSLError) or 'certificate' in to_native(reason).lower():
        return 'ssl'
    return 'connection'


def send(params, body):
    """Send one request. Never raises for HTTP or network errors."""
    out = dict(success=False, status_code=-1, error_type='', response=None, msg='')
    try:
        resp = open_url(
            params['url'],
            data=body,
            method='POST',
            headers={'Content-Type': 'application/json', 'Accept': 'application/json'},
            timeout=params['timeout'],
            validate_certs=params['validate_certs'],
            use_proxy=params['use_proxy'],
            follow_redirects='none',
            http_agent='ansible-status-update',
        )
        out['status_code'] = resp.getcode()
        out['response'] = parse_body(resp.read())
        out['success'] = 200 <= out['status_code'] < 300
        out['msg'] = 'Status update accepted (HTTP %d)' % out['status_code']
        if not out['success']:
            out['error_type'] = 'http'
            out['msg'] = 'Endpoint returned HTTP %d' % out['status_code']
    except HTTPError as e:
        out['status_code'] = e.code
        out['error_type'] = 'http'
        out['response'] = read_error_body(e)
        out['msg'] = 'Endpoint returned HTTP %d: %s' % (e.code, to_native(e.reason))
    except Exception as e:  # URLError, socket, ssl, http.client, bad URL
        out['status_code'] = -1
        out['error_type'] = classify(e)
        out['msg'] = 'No valid response from endpoint (%s): %s' % (
            out['error_type'], to_native(getattr(e, 'reason', e)))
    return out


def should_retry(result):
    if result['success'] or result['error_type'] == 'ssl':
        return False
    code = result['status_code']
    return code == -1 or code == 429 or code >= 500


def main():
    module = AnsibleModule(
        argument_spec=dict(
            url=dict(type='str', required=True),
            request_id=dict(type='str', required=True),
            task_id=dict(type='str', required=True),
            status=dict(type='str', required=True,
                        choices=['Inprogress', 'Completed', 'Failed']),
            comment=dict(type='str', default=''),
            timeout=dict(type='int', default=30),
            retries=dict(type='int', default=0),
            retry_delay=dict(type='int', default=5),
            validate_certs=dict(type='bool', default=True),
            use_proxy=dict(type='bool', default=True),
            fail_on_error=dict(type='bool', default=True),
        ),
        supports_check_mode=True,
    )
    params = module.params

    # Mistakes in the playbook always fail, whatever fail_on_error says.
    if not params['url'].lower().startswith(('http://', 'https://')):
        module.fail_json(msg='url must start with http:// or https://')
    for name in ('request_id', 'task_id'):
        if not params[name].strip():
            module.fail_json(msg='%s must not be empty' % name)
    if params['timeout'] < 1:
        module.fail_json(msg='timeout must be 1 or more')
    for name in ('retries', 'retry_delay'):
        if params[name] < 0:
            module.fail_json(msg='%s must be 0 or more' % name)

    payload = dict((k, params[k]) for k in ('request_id', 'task_id', 'status', 'comment'))

    if module.check_mode:
        now = utc_now()
        module.exit_json(
            changed=False, skipped=True, success=False, status_code=-1, error_type='',
            response=None, elapsed=0.0, started_at=now, finished_at=now, attempts=0,
            payload=payload, msg='Check mode: status update not sent')

    body = json.dumps(payload).encode('utf-8')
    started_at = utc_now()
    start = time.time()
    attempts = 0
    while True:
        attempts += 1
        result = send(params, body)
        if attempts > params['retries'] or not should_retry(result):
            break
        time.sleep(params['retry_delay'])

    result.update(
        changed=False,
        attempts=attempts,
        payload=payload,
        started_at=started_at,
        finished_at=utc_now(),
        elapsed=round(time.time() - start, 3),
    )

    if not result['success']:
        if params['fail_on_error']:
            module.fail_json(**result)
        module.warn('status_update: %s' % result['msg'])
    module.exit_json(**result)


if __name__ == '__main__':
    main()
