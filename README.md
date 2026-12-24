# stockinloop.callback

Reports automation progress to an HTTP endpoint. Requires ansible-core 2.16 or later.

## Install

```bash
ansible-galaxy collection install stockinloop.callback
```

Or in `collections/requirements.yml`:

```yaml
collections:
  - name: stockinloop.callback
    version: ">=1.0.0"
```

## Use

Set the constants once with `module_defaults`, then pass only the status and comment:

```yaml
- name: Automation with status callbacks
  hosts: all
  vars:
    callback_url: "https://itsm.example.com/api/task/status"
    request_id: "REQ0001"
    task_id: "TASK0001"

  module_defaults:
    stockinloop.callback.status_update:
      url: "{{ callback_url }}"
      request_id: "{{ request_id }}"
      task_id: "{{ task_id }}"

  tasks:
    - name: Report progress
      stockinloop.callback.status_update:
        status: Inprogress
        comment: Patching started
      delegate_to: localhost
      run_once: true
      register: callback
```

Use the full module name in both places, otherwise the defaults may not apply.

## Payload

The module sends this JSON as a POST request with no authentication:

```json
{
  "request_id": "REQ0001",
  "task_id": "TASK0001",
  "status": "Inprogress",
  "comment": "Patching started"
}
```

## Options

| Option | Required | Default | Description |
|---|---|---|---|
| `url` | yes | | Endpoint that receives the update |
| `request_id` | yes | | Request identifier, sent as a string |
| `task_id` | yes | | Task identifier, sent as a string |
| `status` | yes | | `Inprogress`, `Completed` or `Failed` |
| `comment` | no | empty | Free-text message |
| `timeout` | no | `30` | Seconds to wait for each attempt |
| `retries` | no | `0` | Extra attempts after a connection error, timeout, HTTP 429 or 5xx |
| `retry_delay` | no | `5` | Seconds between attempts |
| `validate_certs` | no | `true` | Verify the TLS certificate |
| `use_proxy` | no | `true` | Honour the proxy environment variables |
| `fail_on_error` | no | `true` | Set to `false` to warn instead of failing the task |

A retry after a timeout can deliver the same update twice.

## Return values

| Field | Description |
|---|---|
| `success` | Whether the endpoint answered with a 2xx code |
| `status_code` | HTTP code, or `-1` if there was no response |
| `error_type` | `http`, `timeout`, `ssl`, `connection`, or empty on success |
| `response` | Response body, parsed if it is JSON |
| `elapsed` | Total seconds, including retries |
| `started_at`, `finished_at` | UTC start and finish times |
| `attempts` | Number of requests sent |
| `payload` | Payload that was sent |

## Example

`playbooks/example.yml` shows a full run with failure handling. For all module details:

```bash
ansible-doc stockinloop.callback.status_update
```

## License

GPL-3.0-or-later
