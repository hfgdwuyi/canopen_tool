| Bootloader OD |

| Index | Sub | Description | Type | Access | Default / Range / Notes |
|---|---|---|---|---|---|
| 0x1008 | n.a. | Manufacturer Device Name | string[20] | RO | Default: "CanIO Extension S1/S2"*; copied automatically from 0x2008 |
| 0x1009 | n.a. | Manufacturer HW Version (E-state PCBA) | string[20] | RO | Default: "XX"*; copied automatically from 0x2009 |
| 0x100A | n.a. | SW version | string[40] | RO | Hard-coded in software and cannot be changed; e.g. Bootloader_1.0.1.0xbacd |
| 0x1017 | n.a. | Heartbeat timeout | Not specified in this document | Not specified in this document | Present in both Bootloader and Application; defined by [4] |
| 0x1018 | Sub[1] | Vendor ID | uint32 | RO | 0x05000053*; copied from 0x2018.Sub[1] |
| | Sub[2] | Product Code (PCBA Part Number) | uint32 | RO | 12345678*; copied from 0x2018.Sub[2] |
| | Sub[3] | Revision number (PCBA) | uint32 | RO | 0*; copied from 0x2018.Sub[3] |
| | Sub[4] | Serial number (PCBA) | uint32 | RO | 0*; copied from 0x2018.Sub[4] |
| 0x1010 | Sub[1] | Save Asset Parameters (store 0x20XX asset data in EEPROM) | uint32 | RW | Returns SDO abort 0x0606 0000 if writing to EEPROM fails |
| | Sub[2] | Save CAN Configuration Parameters | uint32 | RW | Same as above |
| 0x1F50 | Sub[1] | Program Area 1 (download Application) | domain | WO | Supports both Segmented and Block transfers |
| 0x1F51 | Sub[1] | Program Control 1 | uint8 | RW | Write 1: reset and switch to Application (Application must exist and have a valid CRC) |
| 0x2008 | n.a. | Manufacturer Device Name (writable) | string[20] | RW | CanIO Extension S1/S2* |
| 0x2009 | n.a. | Manufacturer HW Version (writable) | string[20] | RW | XX* |
| 0x2018 | Sub[1] | Vendor ID (writable) | uint32 | RW | 0x05000053* |
| | Sub[2] | Product Code (writable) | uint32 | RW | 12345678* |
| | Sub[3] | Revision number (writable) | uint32 | RW | 0* |
| | Sub[4] | Serial number (writable) | uint32 | RW | 0* |
| 0x2019 | Sub[1] | Part number Component | uint32 | RW | 0* |
| | Sub[2] | Revision Component | uint32 | RW | 0* |
| | Sub[3] | Serial number Component | uint32 | RW | 0* |
| 0x2100 | n.a. | CANCFG Mode (read CAN_CFG1/CAN_CFG2 pin combination) | uint8 | RO | Values 0~3 |
| 0x2101 | Sub[1~3] | Node ID configuration 1~3 | uint8 | RW | 1~127 (0x7F); writing an invalid value returns an SDO abort |
| 0x2102 | Sub[1~3] | Baudrate configuration 1~3 | uint16 | RW | 250k / 500k / 1000k; writing an unsupported value returns an SDO abort |


| Application OD |
| Index | Sub | Description | Type | Access | PDO Mapping | Default / Range / Notes |
|---|---|---|---|---|---|---|
| 0x1006 | n.a. | Communication Cycle | Not specified in this document | Not specified in this document | Not specified in this document | Application only; defined by [4] |
| 0x1008 | n.a. | Manufacturer Device Name | string[20] | RO | No | Same as Bootloader |
| 0x1009 | n.a. | Manufacturer HW Version | string[20] | RO | No | Same as Bootloader |
| 0x100A | n.a. | SW version | string[40] | RO | No | Hard-coded; e.g. Application_1.2.1.0x54ef |
| 0x1017 | n.a. | Heartbeat timeout | Not specified in this document | Not specified in this document | No | Defined by [4] |
| 0x1018 | Sub[1~4] | Vendor ID / Product Code / Revision / Serial number (PCBA) | uint32 | RO | No | Values written by Bootloader |
| 0x1F51 | Sub[1] | Program Control 1 | uint8 | RW | No | Write 0: reset and switch to Bootloader |
| 0x2019 | Sub[1~3] | Part number / Revision / Serial number Component | uint32 | RO | No | Default: 0* |
| 0x2100 | n.a. | CANCFG Mode | uint8 | RO | No | Values 0~3 |
| 0x2101 | Sub[1~3] | Node ID configuration 1~3 | uint8 | RO | No | Application cannot write to EEPROM |
| 0x2102 | Sub[1~3] | Baudrate configuration 1~3 | uint16 | RO | No | Same as above |
| 0x5003 | Sub[1~32] | DI Filter Time (debounce time constant) | uint8 | RW | No | Range 0~255 ms; 0 disables debouncing; default is 5 ms for all; takes effect immediately after writing |
| 0x5101 | n.a. | Temperature Sensor configuration | uint8 | RW | No | Range 0~0xFF; default: 0 |
| 0x5102 | Sub[1] | Limit – High (TEMP-ALERT upper limit) | uint8 | RW | No | Range 0~100; default: 80 |
| | Sub[2] | Limit – Low (TEMP-ALERT lower limit) | uint8 | RW | No | Range 0~100; default: 75 |
| 0x5402 | n.a. | PWM frequency (shared by both channels) | uint32 | RW | No | 1000~30000 Hz; resolution: 1 Hz |
| 0x5403 | Sub[1~4] | E-break 1~4 Duty Cycle | uint8 | RW | Yes, RPDO2 | 0~100%; resolution: 1% |
| 0x6000 | Sub[1~4] | DI Byte 0~3 (debounced Digital Inputs) | uint8 | RO | Yes, TPDO1 | 1 ms sampling period; TPDO1 is sent automatically when any bit changes |
| 0x6200 | Sub[1~3] | DO Byte 0~2 (Digital Outputs) | uint8 | RW | Yes, RPDO1 | Written values are output to hardware immediately |
| 0x6401 | Sub[1] | CanIo_Ext internal Temperature Sensor (TMP75) | int16 | RO | Yes, TPDO2 | Expected range: 0~100 °C; actual values may be outside this range; read every 500 ms; no additional filtering |


| Specific OD |

| 0x6000 Sub | Bit | Signal Name | Corresponding 0x5003 Sub | Special Function |
|---|---|---|---|---|
| Sub[1] | 0 | CAN Power Supply Fault | Sub[1] | n.a. |
| Sub[1] | 1~7 | n.a. (always 0) | Sub[2~8] | n.a. |
| Sub[2] | 0~6 | User Interface Input 1~7 (Keypad Left) | Sub[9~15] | n.a. |
| Sub[2] | 7 | n.a. (always 0) | Sub[16] | n.a. |
| Sub[3] | 0~6 | User Interface Input 1~7 (Keypad Right) | Sub[17~23] | n.a. |
| Sub[3] | 7 | n.a. (always 0) | Sub[24] | n.a. |
| Sub[4] | 0 | I2C Temperature Sensor Alert | Sub[25] | TEMP-ALERT; see CanIO_SW_temperature_TMP75 |
| Sub[4] | 1 | User Interface Voltage Detection | Sub[26] | n.a. |
| Sub[4] | 2~7 | n.a. (always 0) | Sub[27~32] | n.a. |

| 0x6200 Sub | Bit | Signal Name |
|---|---|---|
| Sub[1] | 0~4 | User Interface Output 1~5 (Left) |
| Sub[1] | 5~7 | n.a. |
| Sub[2] | 0~4 | User Interface Output 1~5 (Right) |
| Sub[2] | 5~7 | n.a. |
| Sub[3] | 0~3 | E-Break-1~4 power enable |
| Sub[3] | 4 | User Interface LED Output Enable |
| Sub[3] | 5 | User Interface Power Supply Enable |
| Sub[3] | 6 | CAN Power Supply Enable |
| Sub[3] | 7 | n.a. |

| PDO | Communication Parameters | Values | Mapping Parameters | Mapped Contents |
|---|---|---|---|---|
| RPDO1 | 0x1400.Sub[1] / Sub[2] | COB-ID 0x200 / Type 0xFF | 0x1600.Sub[1~3] | 0x62000108 / 0x62000208 / 0x62000308, i.e. 0x6200.Sub[1~3] |
| RPDO2 | 0x1401.Sub[1] / Sub[2] | COB-ID 0x300 / Type 0xFF | 0x1601.Sub[1~4] | 0x54030108 / 0x54030208 / 0x54030308 / 0x54030408, i.e. 0x5403.Sub[1~4] |
| TPDO1 | 0x1800.Sub[1] / [2] / [3] / [5] | COB-ID 0x180 / Type 0xFE / Inhibit 0 / Event timer 0 | 0x1A00.Sub[1~4] | 0x60000108 / 0x60000208 / 0x60000308 / 0x60000408, i.e. 0x6000.Sub[1~4] |
| TPDO2 | 0x1801.Sub[1] / [2] / [3] / [5] | COB-ID 0x280 / Type 0xFE / Inhibit 0 / Event timer 0 | 0x1A01.Sub[1] | 0x64010110, i.e. 0x6401.Sub[1] |