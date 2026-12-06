import copy
import importlib.util
from pathlib import Path
import unittest


path = Path(__file__).resolve().parents[3] / 'deploy' / 'check-profile-transfer.py'
spec = importlib.util.spec_from_file_location('profile_transfer_deployment', path)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class ProfileTransferDeploymentTest(unittest.TestCase):
    def test_rejects_mixed_containers_and_configuration(self):
        image = 'sha256:' + 'a'*64
        env = ['PROFILE_AUTHORITY_ENFORCED=1', 'PROFILE_DEFAULT_OWNER_ID=default',
               'PROFILE_DATABASE_ROUTES_FILE=/routes/routes.json', 'PGHOST=database',
               'PGDATABASE=companion_user_profile', 'PGUSER=profile', 'PGPASSWORD=secret']
        containers = [{'Config':{'Labels':{'com.docker.compose.service':service},'Env':env.copy(),
                                 'Cmd':check.COMMANDS[service], 'Entrypoint':None,
                                 'User':'65532:65532','WorkingDir':'/app'},
                       'State':{'Status':'running'},'Image':image,
                       'Mounts':[{'Type':'bind','Source':'/host/routes','Destination':'/routes','RW':False}]}
                      for service in sorted(check.SERVICES)]
        self.assertEqual(check.validate(containers,image),4)
        cases = []
        cases.append(containers[:-1])
        cases.append(containers+[copy.deepcopy(containers[0])])
        for mutate in (
            lambda c: c[0]['State'].update(Status='exited'),
            lambda c: c[0].update(Image='sha256:'+'b'*64),
            lambda c: c[0]['Config']['Env'].__setitem__(0,'PROFILE_AUTHORITY_ENFORCED=0'),
            lambda c: c[0]['Config']['Env'].__setitem__(-1,'PGPASSWORD=other-secret'),
            lambda c: c[0]['Mounts'][0].update(Source='/different/routes'),
            lambda c: c[0]['Mounts'][0].update(RW=True),
            lambda c: c[0]['Config']['Env'].append('PROFILE_AUTHORITY_ENFORCED=1'),
            lambda c: c[0]['Config'].update(Cmd=['sleep','300']),
            lambda c: c[0]['Config'].update(Entrypoint=['/bin/sh']),
            lambda c: c[0]['Config']['Env'].append('PYTHONPATH=/outside'),
            lambda c: c[0]['Mounts'].append({'Type':'bind','Source':'/host/code','Destination':'/app/services','RW':False}),
        ):
            altered = copy.deepcopy(containers)
            mutate(altered)
            cases.append(altered)
        for case in cases:
            with self.subTest(case=cases.index(case)), self.assertRaises(ValueError) as error:
                check.validate(case,image)
            self.assertNotIn('secret',str(error.exception))
        with self.assertRaises(ValueError):
            check.validate(containers,'companion:latest')


if __name__ == '__main__':
    unittest.main()
