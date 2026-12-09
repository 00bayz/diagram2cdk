import * as cdk from 'aws-cdk-lib/core';
import * as apigateway from 'aws-cdk-lib/aws-apigateway';
import * as dynamodb from 'aws-cdk-lib/aws-dynamodb';
import * as lambda from 'aws-cdk-lib/aws-lambda';
import * as sqs from 'aws-cdk-lib/aws-sqs';
import * as lambdaEventSources from 'aws-cdk-lib/aws-lambda-event-sources';
import {Construct} from 'constructs';

/** Infrastructure generated from an AWS architecture diagram. */
export class GeneratedStack extends cdk.Stack {
  constructor(scope: Construct, id: string, props?: cdk.StackProps) {
    super(scope, id, props);

    const paymentsApi = new apigateway.RestApi(this, 'PaymentsApi', {
      restApiName: 'Payments',
    });

    const chargeCardFn = new lambda.Function(this, 'ChargeCardFn', {
      runtime: lambda.Runtime.NODEJS_24_X,
      handler: 'index.handler',
      code: lambda.Code.fromInline(
        'exports.handler = async (event) => { return { statusCode: 200, body: JSON.stringify({ message: "Charge Card executed" }) }; };',
      ),
    });

    const paymentJobsQueue = new sqs.Queue(this, 'PaymentJobsQueue');

    const settlePaymentFn = new lambda.Function(this, 'SettlePaymentFn', {
      runtime: lambda.Runtime.NODEJS_24_X,
      handler: 'index.handler',
      code: lambda.Code.fromInline(
        'exports.handler = async (event) => { return { statusCode: 200, body: JSON.stringify({ message: "Settle Payment executed" }) }; };',
      ),
    });

    const ledgerTable = new dynamodb.Table(this, 'LedgerTable', {
      partitionKey: {name: 'id', type: dynamodb.AttributeType.STRING},
    });

    paymentsApi.root
      .addResource('charge')
      .addMethod('POST', new apigateway.LambdaIntegration(chargeCardFn));

    paymentJobsQueue.grantSendMessages(chargeCardFn);

    settlePaymentFn.addEventSource(
      new lambdaEventSources.SqsEventSource(paymentJobsQueue),
    );

    ledgerTable.grantWriteData(settlePaymentFn);
  }
}
