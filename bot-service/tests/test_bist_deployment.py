import json
from pathlib import Path
import unittest


class BistDeploymentTests(unittest.TestCase):
    def test_disabled_isolated_function_and_bounded_execution(self):
        root=Path(__file__).resolve().parents[1]
        template=json.loads((root/'deployment/bist-stack.json').read_text())
        self.assertEqual(template['Parameters']['BistEnabled']['Default'],'false')
        self.assertEqual(template['Parameters']['ScheduleEnabled']['Default'],'false')
        self.assertEqual(template['Conditions']['RunBist'], {'Fn::And': [
            {'Fn::Equals': [{'Ref': 'BistEnabled'}, 'true']},
            {'Fn::Equals': [{'Ref': 'ScheduleEnabled'}, 'true']},
        ]})
        self.assertEqual(template['Resources']['BistSchedule']['Properties']['State'],
                         {'Fn::If': ['RunBist', 'ENABLED', 'DISABLED']})
        resources=template['Resources']
        function=resources['BistFunction']['Properties']
        self.assertEqual(function['ImageConfig']['Command'],['bist_lambda.handler'])
        self.assertNotIn('ReservedConcurrentExecutions',function)
        from bist_equity_repository import SCAN_LEASE_SECONDS
        self.assertGreater(SCAN_LEASE_SECONDS,function['Timeout'])
        self.assertEqual(function['Timeout'],900)
        self.assertEqual(resources['BistLogs']['Properties']['RetentionInDays'],14)
        self.assertEqual(resources['BistSchedule']['Properties']['ScheduleExpression'],'cron(45 8-14 ? * MON-FRI *)')
        self.assertEqual(resources['BistAsyncPolicy']['Properties']['MaximumRetryAttempts'],0)
        self.assertNotIn('MONGODB_URI',function['Environment']['Variables'])
        self.assertIn('CMD ["main.handler"]',(root/'Dockerfile').read_text())
        policies=resources['BistRole']['Properties']['Policies'][0]['PolicyDocument']['Statement']
        self.assertEqual(len(policies),1)
        self.assertNotIn('secretsmanager',json.dumps(template).lower())
        self.assertTrue(template['Parameters']['MongoUri']['NoEcho'])
        self.assertEqual(function['Environment']['Variables']['BIST_MONGODB_URI'],{'Ref':'MongoUri'})
        self.assertEqual(function['Environment']['Variables']['BIST_MONGODB_DATABASE'],{'Ref':'MongoDatabase'})
        self.assertNotIn('KmsKeyArn',function)
        self.assertNotIn('*',[statement['Resource'] for statement in policies])
