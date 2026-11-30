import time
import canopen
import logging
import sys
import os


def switchToBoot():
    node.sdo[0x1F51][1].raw = 0

def switchToApp():
    node.sdo[0x1F51][1].raw = 1

def heartbeatCallback(arg):
    print(hex(arg))

if __name__ == "__main__":

    filename = '../../build/application/application.bin'

    # Start with creating a network representing one CAN bus
    network = canopen.Network()
    node = canopen.RemoteNode(0x34, '../../src/bootloader/obj_dic/bootloader.eds')
    network.add_node(node)
    network.connect(bustype="ixxat", channel=0, bitrate=500000)

    # The target node has heartbeat producer disabled (0x1017 = 0), so wait_for_heartbeat()
    # will always fail. We must not wait for heartbeat to confirm OPERATIONAL state here.
    node.sdo.RESPONSE_TIMEOUT = 1
    node.sdo.MAX_RETRIES = 5

    # CANopen NMT command: 0x01 = Start/Enter OPERATIONAL, 0x80 = Reset Node.
    # 128 decimal is 0x80, not OPERATIONAL start.
    node.nmt.send_command(0x01)
    time.sleep(0.2)

    if ("Application" in node.sdo[0x100A].raw):
        print("Application is active, switching to bootloader")
        switchToBoot()
        time.sleep(2)
    print("Value = ", node.sdo[0x100A].raw)
    
    filesize = os.path.getsize(filename)

    with open(filename, 'rb') as infile, node.sdo[0x1f50][1].open('wb', size=filesize, block_transfer  = False) as outfile:
        # Iteratively transfer data without having to read all into memory
        while True:
            data = infile.read(256)
            print('#', end='', flush=True)
            if not data:
                break
            outfile.write(data)
    switchToApp()
    network.disconnect()

