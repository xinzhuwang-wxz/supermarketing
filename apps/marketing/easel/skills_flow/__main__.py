"""Execute one delegated local workflow through the running workbench."""

import argparse
import json

from fastapi import HTTPException
import httpx

from .grants import read


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grant", required=True)
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--inputs", default="{}", help="JSON object")
    args = parser.parse_args()
    try:
        record = read(args.grant)
        url = f"http://127.0.0.1:{args.port}"
        with httpx.Client(timeout=90, trust_env=False) as client:
            response = client.post(
                url + "/api/skills-flow/agent",
                headers={"Origin": url, "X-Flow-Grant": args.grant + "." + record["secret"]},
                json={"requestId": args.request_id, "inputs": json.loads(args.inputs)},
            )
            print(json.dumps(response.json(), ensure_ascii=False))
            return 0 if response.is_success else 1
    except HTTPException as exc:
        parser.error(exc.detail)
    except (httpx.HTTPError, ValueError):
        parser.error("请检查 JSON 和本机服务，重试沿用原请求编号与输入")


if __name__ == "__main__":
    raise SystemExit(main())
