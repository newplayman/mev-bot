import sys,unittest
def guard(event,args):
 if event in ('socket.connect','socket.bind'):
  address=args[1]
  if isinstance(address,tuple) and address[0] not in ('127.0.0.1','::1'):raise RuntimeError('ROOT_EXTERNAL_NETWORK_BLOCKED')
sys.addaudithook(guard)
sys.dont_write_bytecode=True
s=unittest.defaultTestLoader.loadTestsFromNames(['test_arb_candidate','test_t434_runtime_adapter'])
r=unittest.TextTestRunner(verbosity=2).run(s)
sys.exit(not r.wasSuccessful())
