"""Fix ONLY documented public randomness to test protocol-role scheduling."""
from verify_metadata import main as verify


if __name__ == '__main__':
    for repeat in range(2):
        verify(f'metadata-diagnosis/seeded-default-{repeat}', {'public_seed':20261102})
    for repeat in range(2):
        verify(f'metadata-diagnosis/seeded-network-{repeat}',
               {'public_seed':20261102,'network_sort':True,'pre_barrier':True})
