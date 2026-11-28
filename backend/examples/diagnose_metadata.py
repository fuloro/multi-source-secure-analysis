"""Controlled repeats; keep every original log. Any computational failure stops."""
from verify_metadata import main as verify


if __name__ == '__main__':
    for repeat in range(2):
        verify(f'metadata-diagnosis/default-{repeat}')
    for repeat in range(2):
        verify(f'metadata-diagnosis/network-{repeat}', {'network_sort': True, 'pre_barrier': True})
