Write the body of the constructor of an AWS CDK v2 TypeScript stack for this architecture. Each connection is an arrow from source to target.

$architecture

Create exactly these constructs, with these construct ids (the second constructor argument), and no others:

$construct_ids

Requirements:
- Write only the statements inside the constructor, after super(scope, id, props). No imports, no class.
- These modules are already imported; use only these names:
$imports
- Lambda functions use inline placeholder code and lambda.Runtime.NODEJS_24_X.
- Implement each connection with the CDK mechanism that makes it work at runtime (an integration, a grant method for permissions, or an event source), following the arrow label (e.g. "reads" means read-only access, "writes" means write-only access). Grant no access that no arrow asks for.
- Leave out services of type "unsupported" and every arrow to or from them.
- Do not implement these arrows, and do not add services to work around them; they are design problems for the user:
$not_built
- Build each arrow exactly as shown (and nothing else between these services):
$arrows
- Do not set physical names (bucketName, tableName, queueName, functionName, userPoolName, ...); let CDK generate them.
- Never use `any`, `as any`, `@ts-ignore` or `@ts-nocheck`.
- Reply with only the TypeScript statements.
