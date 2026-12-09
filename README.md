# diagram2cdk

Generates TypeScript AWS CDK projects from AWS architecture diagrams
using two local models. The app checks the stack against the reading and
explains where a run stopped or which connections need review. You can
generate a project without an AWS account.

**Supported services (15):**
- **Compute:** Lambda, ECS (including Fargate), EC2.
- **Storage and databases:** S3, DynamoDB, RDS (an Aurora icon is built as
  an RDS instance).
- **Messaging and events:** SQS, SNS, EventBridge, Step Functions, Kinesis.
- **Front door:** API Gateway, CloudFront, Elastic Load Balancing.
- **Sign-in:** Cognito.

## How it works

![How the files work together: the app, the pipeline, the reader and writer modules, and the two local model servers](docs/architecture.png)

A vision model reads the diagram in two passes (services, then arrows), and
code compares the icon types it finds with the reading. A code model writes
the CDK, checked by `cdk synth` and against the reading. The run stops, with
an explanation, if a service is unsupported or the icons and the reading
clearly disagree.

## Requirements

- **Machine:** a Mac with Apple silicon. Tested with 48 GB of memory. The two
  models run one at a time, and the larger needs about 25 GB.
- **Disk:** about 35 GB for the models.
- **Tools:**
  - [uv](https://docs.astral.sh/uv/), which installs Python 3.12 and the
    dependencies;
  - Node.js with npm (tested with Node 26);
  - [Graphviz](https://graphviz.org/) (`brew install graphviz`), which lays
    out the redrawn diagram.

## Setup

```sh
cd diagram2cdk
uv sync
(cd cdk_base && npm ci)
uv run hf download mlx-community/Qwen3.5-9B-MLX-8bit \
    --local-dir models/Qwen3.5-9B-MLX-8bit
uv run hf download mlx-community/Qwen3-Coder-30B-A3B-Instruct-6bit \
    --local-dir models/Qwen3-Coder-30B-A3B-Instruct-6bit
```

Code checks: `uvx ruff format --check . && uvx ruff check .`,
`uv run pylint src`, `uvx basedpyright`.

## Usage

```sh
uv run diagram2cdk-app          # then open http://127.0.0.1:7860
```

- Click one of the diagrams (or upload your own), then **Run**. A run takes
  1–2 minutes.
- **Recent runs** opens the saved result without running the models again.
- The program starts and stops the model servers itself, on `127.0.0.1`
  ports 8080 and 8081.
- Each run saves the files it produced in `out/<date>-<time>/`. If it
  stops on an unsupported service or icon mismatch, it saves the partial
  reading, the icon check image, the reader's replies and `report.md`.
  Runs that reach packaging also save the redrawn diagram, the CDK project
  and its ZIP, and each writer round's prompt, code and problems. The app
  marks the run as failed if the last draft still fails its checks.

**Deploying a generated project**

Deployment is untested. Use a run marked **Success** and your own AWS
credentials.

```sh
cd out/<date>-<time>/cdk_project && npm ci   # a run marked Success
npx cdk bootstrap      # once per AWS account and region
npx cdk deploy
```

The Lambda functions contain placeholder code.

## Using the models without this code

On a Mac, `mlx_vlm.server` serves the vision model and `mlx_lm.server` the
code model; the examples below are written for them. Other OpenAI-compatible
servers (LM Studio, Ollama, llama.cpp, vLLM) should work if they run a vision
model and accept images as base64 data URLs (not tested).

Start the vision model:

```sh
MLX_MPI_LIBNAME=disabled uv run mlx_vlm.server \
    --model models/Qwen3.5-9B-MLX-8bit --host 127.0.0.1 --port 8080
```

- Wait until `curl -s http://127.0.0.1:8080/health` shows
  `"model_ready": true`. The server answers before the model is loaded.
- Stop this server before using the app, so the app can start and stop its
  own. The app reuses a server that's already ready on port 8080 and leaves
  it running, and it asks for the model by its absolute path, so this server
  could load the model a second time.

**How to send images:** put them in one user message, after the text, as
base64 data URLs, in the order the prompt names them. With `curl`:

```sh
IMG=$(base64 -i examples/02_signup_queue.png)  # on Linux, use -w0 for -i
curl -s http://127.0.0.1:8080/v1/chat/completions -H 'Content-Type: application/json' -d @- <<EOF
{"model": "models/Qwen3.5-9B-MLX-8bit", "temperature": 0, "max_tokens": 300,
 "messages": [{"role": "user", "content": [
   {"type": "text", "text": "List the AWS services in this diagram."},
   {"type": "image_url", "image_url": {"url": "data:image/png;base64,$IMG"}}]}]}
EOF
```

This Python example uses the prompt from the app's first reader pass.

```python
import base64
import string

from openai import OpenAI


def image(path):
    data = base64.b64encode(open(path, "rb").read()).decode()
    url = f"data:image/png;base64,{data}"
    return {"type": "image_url", "image_url": {"url": url}}


types = ", ".join(
    f'"{t}"'
    for t in (
        "lambda", "ecs", "ec2", "s3", "dynamodb", "rds", "sqs", "sns",
        "eventbridge", "step_functions", "kinesis", "api_gateway",
        "cloudfront", "elb", "cognito",
    )
)  # fmt: skip
pass1 = open("src/diagram2cdk/prompts/pass1.md").read()
prompt = string.Template(pass1).substitute(types=types)
client = OpenAI(base_url="http://127.0.0.1:8080/v1", api_key="local")
content = [
    {"type": "text", "text": prompt},
    image("src/diagram2cdk/data/reference_sheet_15.png"),  # FIRST image
    image("examples/02_signup_queue.png"),  # SECOND image
]
reply = client.chat.completions.create(
    model="models/Qwen3.5-9B-MLX-8bit",
    temperature=0,
    max_tokens=4000,
    messages=[{"role": "user", "content": content}],
)
print(reply.choices[0].message.content)
```

**The prompts** are in `src/diagram2cdk/prompts/`. Each `$name` is filled in
by the program.

| Prompt | Model | Sent with |
|---|---|---|
| `pass1.md` | vision | the reference sheet (`src/diagram2cdk/data/reference_sheet_15.png`), then the diagram |
| `pass2.md` | vision | the diagram, with `$services` as `- id: label` lines |
| `correction.md` | vision | the pass's original prompt, the latest reply and the validation errors, with the same images again |
| `writer.md` | code | `reference.md` (API excerpts) appended |
| `fix.md` | code | the original prompt, the latest code and the problems found (no images) |

## Limitations

- The run stops when the reader marks a service as unsupported.
- Arrows with no match in the CDK connection graph are left out and listed
  for review.
- The icon check is tuned for draw.io-style AWS icons. The app can continue
  when the check is inconclusive.
- The Lambda code is a placeholder.
- One run at a time.
- As packaged, it starts MLX servers, so it needs Apple silicon. On other
  machines, use the models directly (above).
