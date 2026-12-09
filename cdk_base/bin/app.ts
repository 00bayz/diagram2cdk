#!/usr/bin/env node
import * as cdk from 'aws-cdk-lib/core';
import {GeneratedStack} from '../lib/stack';

const app = new cdk.App();
new GeneratedStack(app, 'GeneratedStack');
