"""CLI qualification trust-root pin tests; local git only, no RPC or signer."""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import create_entrypoint as ce
import native_wei as nw

ROOT=Path(__file__).resolve().parents[1]

class T197CliTrustRootTests(unittest.TestCase):
    def _git(self,root,*args):
        return subprocess.run(['git','-C',str(root),*args],check=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE).stdout.decode().strip()

    def _manifest(self,trusted_root):
        root=Path(tempfile.mkdtemp(prefix='t197-qualification-',dir=ROOT/'test-artifacts'))
        self._git(root,'init','-q')
        binding={'stage':'create','r2_sha256':nw.R2_SHA,
            'sender_sha256':ce.hash_file(ROOT/'create_entrypoint.py'),
            'r2_sender_sha256':ce.R2_SENDER_FILE_SHA,**ce.binding_for_current_package(ROOT)}
        artifacts=[]
        reviewers=('independent-reviewer-fixture','level1-reviewer-fixture')
        roles=('independent_review','level1_review')
        for role,reviewer in zip(roles,reviewers):
            stem=role.replace('_','-')
            output=root/f'{stem}.stdout';output.write_text('original offline test executor output\n')
            review={'verdict':'ACCEPT','author_uuid':ce.AUTHOR_UUID,'reviewer_uuid':reviewer,
                'executor_pid':os.getpid(),'executor_output_path':output.name,
                'executor_output_sha256':ce.hash_file(output),**binding}
            dispatch=root/f'{stem}-dispatch.json'
            dispatch.write_text(json.dumps({k:review[k] for k in ('executor_pid','author_uuid','reviewer_uuid','executor_output_path','executor_output_sha256')},sort_keys=True))
            review.update(executor_dispatch_path=dispatch.name,executor_dispatch_sha256=ce.hash_file(dispatch))
            review_path=root/f'{stem}-review.json';review_path.write_text(json.dumps(review,sort_keys=True))
            artifacts.append({'role':role,'path':review_path.name,'sha256':ce.hash_file(review_path),
                'reviewer_uuid':reviewer,'verdict':'ACCEPT',**binding,
                'art_git_commit':'pending','art_review_path':review_path.name,
                'executor_pid':review['executor_pid'],'author_uuid':review['author_uuid'],
                'executor_output_path':review['executor_output_path'],'executor_output_sha256':review['executor_output_sha256'],
                'executor_dispatch_path':dispatch.name,'executor_dispatch_sha256':review['executor_dispatch_sha256']})
        chain=root/'qualification-chain.json';chain.write_text('{"fixture":"accepted-chain"}\n')
        self._git(root,'add','.')
        self._git(root,'-c','user.name=Offline Test','-c','user.email=offline@example.invalid','commit','--no-gpg-sign','-m','test: prepare local review provenance')
        commit=self._git(root,'rev-parse','HEAD')
        for artifact in artifacts:artifact['art_git_commit']=commit
        manifest={'stage':'create',**binding,'artifacts':artifacts,
            'existing_stage_chain':[{'verdict':'ACCEPT','verified':True}],
            'root_verifier_sha256':trusted_root,'qualification_chain_file':chain.name,
            'qualification_chain_sha256':ce.hash_file(chain)}
        path=root/'qualification.json';path.write_text(json.dumps(manifest,sort_keys=True))
        return root,path

    def _run_cli(self,manifest,repo,out):
        argv=['create_entrypoint.py','--mode','readonly','--out',str(out),
            '--bootstrap-dir',str(repo/'bootstrap-fixture'),'--bundle',str(manifest)]
        class FakeCoordinator:
            def __init__(self,**kwargs):self.qualification=kwargs['qualification']
            def run(self,**kwargs):
                qualification=self.qualification.check(kwargs['stage'])
                status='QUALIFIED_DATA_READY' if qualification['state']=='ACCEPT' else 'READY_FOR_REVIEW'
                return {'status':status,'data_gates':{},'data_gates_pass':True,
                    'stage_qualification':qualification,'rpc_count':0}
        class FakeRpc:
            def __init__(self,*args,**kwargs):pass
        printed=io.StringIO()
        with (patch.object(sys,'argv',argv),patch.object(ce,'REVIEW_REPOSITORY',repo),
              patch.object(nw.BootstrapProof,'load',return_value=nw.BootstrapProof.mock_for_tests()),
              patch.object(ce,'CreateCoordinator',FakeCoordinator),patch.object(ce,'EvidenceRpc',FakeRpc),
              contextlib.redirect_stdout(printed)):
            code=ce.main()
        return code,json.loads(printed.getvalue())

    def test_cli_main_accepts_manifest_with_pinned_trust_root(self):
        repo,manifest=self._manifest(ce.TRUSTED_ROOT_SHA256)
        code,result=self._run_cli(manifest,repo,repo/'out-correct')
        self.assertEqual(code,0)
        self.assertEqual(result['status'],'QUALIFIED_DATA_READY')
        self.assertEqual(result['stage_qualification']['state'],'ACCEPT',result)
        self.assertEqual(result['stage_qualification']['provenance'][0]['review_sha256'],
            json.loads(manifest.read_text())['artifacts'][0]['sha256'])

    def test_cli_main_blocks_manifest_with_different_trust_root(self):
        repo,manifest=self._manifest('0'*64)
        code,result=self._run_cli(manifest,repo,repo/'out-wrong-root')
        self.assertEqual(code,0)
        self.assertEqual(result['status'],'READY_FOR_REVIEW')
        self.assertEqual(result['stage_qualification']['state'],'BLOCKED',result)
        self.assertTrue(any('TRUST_ROOT_MISMATCH' in reason for reason in result['stage_qualification']['reasons']))

if __name__=='__main__':unittest.main(verbosity=2)
