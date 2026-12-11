2.5.1  Test case 1: Boot-up
This section provides a detailed description of the automated testing guidelines for Boot-up testing. 
Test case Boot-up is following this test program.
Program 1:
1.	Confirm the communication method between the PC and the test platform. Ethernet communication interface is EPSU PDM X31 connector; CANopen communication interface is EPSU PDM X32 connector.
2.	Setting AC source 61812 output 230Vac, enable output.
3.	Enable relay module channel 1 contact to set S1 system.
4.	Enable relay module channel 4 (keep close) contact to set external reset operation. (system reset)
5.	Waiting 10s, check whether the PDM and PSM communications are normal.
6.	Clear the CAN log.
7.	Wait for the Boot-up message.
8.	Check if there are any EMCY messages.
9.	Read the standard object:
	- 0x1000 Device Type
	- 0x100A Software Version
	- 0x1018 Identity Object
10.	Send NMT Start Remote Node
11.	Check whether Heartbeat has entered Operational. The data is 0x05.
12.	Check whether the PDO communication is normal.
13.	Check the basic functions of the application.
14.	Record the test results.
15.	Repeat the test 1,000 times.
Test passing conditions: 

2.5.2  Test case 2: SW download
This section provides a detailed description of the automated testing guidelines for SW download testing. 
Test case SW download is following this test program.
Program 2:
1.	Confirm the communication method between the PC and the test platform. Ethernet communication interface is EPSU PDM X31 connector; CANopen communication interface is EPSU PDM X32 connector.
2.	Setting AC source 61812 output 230Vac, enable output.
3.	Enable relay module channel 1 contact to set S1 system.
4.	Waiting 10s, check whether the PDM and PSM communications are normal. 
5.	Clear the CAN log.
6.	Build the firmware.
7.	Calculate CRC32
8.	Generate manifest.json: version, size, crc, hardware_id, signature.
9.	Test the connection CAN of the master station.
10.	Read the current version number of the DUT.
11.	Send the "Enter Bootloader" command.
12.	The DUT restarts to enter the Bootloader.
13.	Wait for the Boot-up message from the Bootloader.
14.	Read the Bootloader version and confirm that the entry was successful.
15.	Write ImageSize, ImageCRC32, and ImageVersion.
16.	Send Begin Download
17.	Send firmware data using SDO Block Download
18.	Send Verify Image
19.	Read the status and confirm that the CRC/ signature is correct
20.	Send Program Flash
21.	Wait for the burning to complete
22.	Send Activate and Reset
23.	Wait for the Boot up of the Application
24.	Read the new version number
25.	Record the test results.
26.	Repeat the test 1,000 times.
Test passing conditions:

2.5.3  Test case 3: Power on-off
This section provides a detailed description of the automated testing guidelines for power on-off testing.
Test case EPSU power on-off, Digital inputs and outputs, PDM 230Vac and 24Vdc are following this test program.
Program 3:
1.	Confirm the communication method between the PC and the test platform. Ethernet communication interface is EPSU PDM X31 connector; CANopen communication interface is EPSU PDM X32 connector.
2.	Setting AC source 61812 output 230Vac, enable output.
3.	Delay 10s.
4.	Check PSM Output, AC power: 230Vac +/- 5Vac; DC power: 24Vdc +/- 1Vdc.
5.	Check PDM AC input power: 230Vac +/- 5Vac; DC input power: 24Vdc +/- 1Vdc; internal 5V power: 5Vdc+/- 0.5Vdc; 3V3 power: 3.3Vdc+/- 0.1Vdc; 12 DC power: 12Vdc +/- 0.5Vdc. (Internal ADC)
6.	Delay 10s.
7.	Setting PDM system configure.
8.	Enable relay module channel 1 contact to set S1 system.
9.	Read whether the PDM system configuration is correct (S1 SYSTEM).
10.	Delay 10s.
11.	Enable relay module channel 2 contact to set S2 chassis system.
12.	Enable relay module channel 4 (contact from open to close 1s) to set external reset operation.
13.	Delay 5s
14.	Read whether the PDM system configuration is correct (S2 Chassis SYSTEM).
15.	Delay 10s.
16.	Enable relay module channel 2, 3 contact to set S2 solo system.
17.	Enable relay module channel 4 (contact from open to close 1s) to set external reset operation.
18.	Delay 5s.
19.	Read whether the PDM system configuration is correct (S2 SOLO SYSTEM).
20.	Delay 5s.
21.	Enable relay module channel 1 contact to set S1 system.
22.	Enable relay module channel 4 (contact from open to close 1s) contact to set external reset operation.
23.	Delay 5s.
24.	Enable relay module channel 5 contact (0.25s-5s) to set S1 system on.
25.	Delay 20s.
26.	Check PDM PAC, PDC channel output.
27.	Read voltage monitor module (Add detailed channel information).
28.	Channel 1(PDC1), Channel 3(PDC3), Channel 1(PDC4), Channel 6(PDC6), Channel 7(PDC7), output voltage 24Vdc +/- 1Vdc. 
29.	Channel 15(PAC3), Channe 16(PAC4), Channel 17(PAC5), Channel 18(PAC6), output voltage 230VAc +/- 5Vac. 
30.	Read IO module (Add detailed channel information).
31.	Channel 1(MAINS_CONNECTED_MCU(OUT3.1)12V), Channel 2(MAINS_CONNECTED_ISPC(OUT3.2) 24V), Channel 3(IS_PC_SITE_ON 12V), Channel 4(APP_HOST_SITE_ON 12V) 
32.	Enable relay module channel 6 contact (TROLLEY_CONNECTED).
33.	Delay 2s.
34.	Check PDM PAC, PDC channel output.
35.	Read voltage monitor module (Add detailed channel information).
36.	Channel 13(PAC1), Channel 14(PAC2) output voltage 230VAc +/- 5Vac.
37.	Read IO module (Add detailed channel information input).
38.	Channel 5(TRL_MU_CONNECTED_MCU(OUT4.2) 24V), Channel 6(TRL_MU_CONNECTED_IS_PC (OUT4.1) 12V).
39.	Delay 5s.
40.	Enable IO module(output).
41.	Channel 10(IS_PC_ALIVE) 12V), Channel 11(APP_HOST_ALIVE_(OUT4.1) 12V)
42.	Delay 2s.
43.	Enable relay module channel 5 contact (0.25s-5s) to set S1 system off.
44.	Check PDM PAC, PDC channel output.
45.	Read voltage monitor module (Add detailed channel information).
46.	Channel 3(PDC3), Channel 1(PDC4), Channel 6(PDC6), output voltage 24Vdc +/- 1Vdc. 
47.	Channel 13(PAC1), Channel 14(PAC2), Channel 15(PAC3), Channe 16(PAC4), Channel 17(PAC5), Channel 18(PAC6), output voltage 0Vac. 
48.	Read IO module (Add detailed channel information).
49.	Channel 1(MAINS_CONNECTED_MCU(OUT3.1) 0V), Channel 2(MAINS_CONNECTED_ISPC(OUT3.2) 0V), Channel 3(IS_PC_SITE_ON 0V), Channel 4(APP_HOST_SITE_ON 0V).
50.	Delay 60s.
51.	Enable IO module(output).
52.	Channel 10(IS_PC_ALIVE) 0V), Channel 11(APP_HOST_ALIVE(OUT4.1) 0V)
53.	Delay 5s.
54.	Channel 3(PDC3), Channel 1(PDC4), Channel 6(PDC6), output voltage 0Vdc
55.	EPSU system off.
56.	Delay 10s.
57.	Disable AC source 61812 output, system power off.
58.	Repeat 500 times.
Test passing conditions: 
1.	S1, S2 Chassis, S2 SOLO system configure are ok;
2.	System on, PDM output status is right;
3.	System off, PDM output status is right;
4.	During system on, TROLLEY_CONNECTED connection and disconnection status is right;
5.	During system off, IS_PC_ALIVE, APP_HOST_ALIVE status and PDC outputs are right.
2.5.4  Test case 4: Power input
This section provides a detailed description of the automated testing guidelines for power input testing.
Test case EPSU power input is following this test program.
Program 4:
1.	Confirm the communication method between the PC and the test platform. Ethernet communication interface is EPSU PDM X31 connector; CANopen communication interface is EPSU PDM X32 connector.
2.	Setting AC source 61812 output 80Vac, enable output.
3.	Enable relay module channel 2 contact to set S2 chassis system.
4.	Delay 10s.
5.	Check PSM Output and error message, AC power: 0V; DC power: 0V. PSM error message: input under voltage.
6.	Check PDM power input and error message. AC input power: 0V; DC input power: 0V; internal 5V power: 5Vdc+/- 0.5Vdc; 3V3 power: 3.3Vdc+/- 0.1Vdc; 12 DC power: 12Vdc +/- 0.5Vdc (Internal ADC). error message: ME-BOX error.
7.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system on.
8.	Invalid operation, PDM PAC, PDC no output. (ME BOX error).
9.	Adjusting AC source 61812 output to 90Vac.
10.	Delay 10s.
11.	Check PSM Output and error message: 230Vac +/- 5Vac; DC power: 24Vdc +/- 1Vdc. No error message.
12.	Check PDM power input and error message. 230Vac +/- 5Vac; DC power: 24Vdc +/- 1Vdc.; internal 5V power: 5Vdc+/- 0.5Vdc; 3V3 power: 3.3Vdc+/- 0.1Vdc; 12 DC power: 12Vdc +/- 0.5Vdc. error message: No error message. (Internal ADC).
13.	Enable relay module channel 6 contact (0.25s-5s) to set S2 system on.
14.	Delay 5s.
15.	Check PDM PAC, PDC channel output.
16.	Read voltage monitor module (Add detailed channel information).
17.	Channel 1(PDC1), Channel 2(PDC2), Channel 3(PDC3), Channel 1(PDC4), Channel 6(PDC6), Channel 7(PDC7), output voltage 24Vdc +/- 1Vdc. 
18.	Channel 13(PAC1), Channel 14(PAC2), Channel 15(PAC3), Channe 16(PAC4), Channel 17(PAC5), Channel 18(PAC6), output voltage 230VAc +/- 5Vac.
19.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system off.
20.	Delay 5s.
21.	Setting AC source 61812 output 270Vac.
22.	Delay 5s.
23.	Check PSM Output and error message, AC power: 0V; DC power: 0V. PSM error message: Input over voltage.
24.	Check PDM power input and error message. AC input power: 0V; DC input power: 0V; internal 5V power: 5Vdc+/- 0.5Vdc; 3V3 power: 3.3Vdc+/- 0.1Vdc; 12 DC power: 12Vdc +/- 0.5Vdc. (Internal ADC). Error message: ME-BOX error.
25.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system on.
26.	Invalid operation, PDM PAC, PDC no output.
27.	Adjusting AC source 61812 output to 256Vac.
28.	Delay 10s.
29.	Check PSM Output and error message: 230Vac +/- 5Vac; DC power: 24Vdc +/- 1Vdc. No error message.
30.	Check PDM power input and error message. 230Vac +/- 5Vac; DC power: 24Vdc +/- 1Vdc.; internal 5V power: 5Vdc+/- 0.5Vdc; 3V3 power: 3.3Vdc+/- 0.1Vdc; 12 DC power: 12Vdc +/- 0.5Vdc. (Internal ADC). Error message: No error message.
31.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system on.
32.	Delay 5s.
33.	Check PDM PAC, PDC channel output.
34.	Read voltage monitor module (Add detailed channel information).
35.	Channel 1(PDC1), Channel 2(PDC2), Channel 3(PDC3), Channel 1(PDC4), Channel 6(PDC6), Channel 7(PDC7), output voltage 24Vdc +/- 1Vdc. 
36.	Channel 13(PAC1), Channel 14(PAC2), Channel 15(PAC3), Channe 16(PAC4), Channel 17(PAC5), Channel 18(PAC6), output voltage 230VAc +/- 5Vac.
37.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system off.
38.	Delay 5s.
39.	Disable AC source 61812 output, system power off.
40.	Repeat 100 times.
Test passing conditions: 
1.	Input voltage is 80Vac, PSM is under voltage protection, AC, DC power outputs are failed; PDM is ME BOX error status.  system on operation is invalid.
2.	 Input voltage is 90Vac, PSM AC, DC power outputs are normal. PDM set system on operation works, and PAC, PDC outputs are normal.
3.	Input voltage is 270Vac, PSM is over voltage protection, AC, DC power outputs are failed; PDM is ME BOX error status.  system on operation is invalid.
4.	Input voltage is 256Vac, PSM AC, DC power outputs are normal. PDM set system on operation works, and PAC, PDC outputs are normal.
2.5.5  Test case 5: EPSU Power output
This section provides a detailed description of the automated testing guidelines for power output testing.
Test case EPSU power output is following this test program.
Program 5:
1.	Confirm the communication method between the PC and the test platform. Ethernet communication interface is EPSU PDM X31 connector; CANopen communication interface is EPSU PDM X32 connector.
2.	Setting AC source 61812 output 230Vac, enable output.
3.	Enable relay module channel 2 contact to set S2 chassis system.
4.	Enable relay module channel 6 contact (TROLLEY_CONNECTED).
5.	Delay 5s.
6.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system on.
7.	Delay 10s.
8.	Check PDM PAC, PDC channel output.
9.	Read voltage monitor module (Add detailed channel information).
10.	Channel 1(PDC1), Channel 2(PDC2), Channel 3(PDC3), Channel 1(PDC4), Channel 6(PDC6), Channel 7(PDC7), output voltage 24Vdc +/- 1Vdc. 
11.	Channel 13(PAC1), Channel 14(PAC2), Channel 15(PAC3), Channe 16(PAC4), Channel 17(PAC5), Channel 18(PAC6), output voltage 230VAc +/- 5Vac. 
12.	Read IO module (Add detailed channel information).
13.	Channel 1(MAINS_CONNECTED_MCU(OUT3.1)12V), Channel 2(MAINS_CONNECTED_ISPC(OUT3.2) 24V), Channel 3(IS_PC_SITE_ON 12V), Channel 4(APP_HOST_SITE_ON 12V), Channel 5(TRL_MU_CONNECTED_MCU(OUT4.2) 24V), Channel 6(TRL_MU_CONNECTED_IS_PC (OUT4.1) 12V).
14.	Read IO module (Add detailed channel information input).
15.	Channel 5(TRL_MU_CONNECTED_MCU(OUT4.2) 24V), Channel 2(TRL_MU_CONNECTED_IS_PC (OUT4.1) 12V).
16.	Delay 5s.
17.	Setting AC load 63804 CC mode, 1.3A current. Setting PDC1, PDC2 63004 load, 5A, 10A. （Change the parameters according to the actual connection load）
18.	Enable PAC3 power relay S3, PDC1, PDC2 power relay S5. S6. Total power output AC 300W, DC 360W. Keep time 20 minutes. 
19.	Monitor the voltage, current sample board and record channels current
20.	Voltage module Channel 1 AC voltage is 230VaC+/- 5Vac；DC channel 1, 2 voltage is 24Vdc +/- 3Vdc.
21.	AC current module Channel 3 AC current is 1.3A +/- 0.2A. DC module Channel 1, Channel 2 is 5A +/- 0.2A, 10A +/- 0.2A.
22.	Keep time 20 minutes.
23.	Setting AC load 63804 CC mode, Setting PDC3, PDC4 63004 load, 10A, 15A.
24.	Enable PAC2, PAC3, PAC4 power relay S2, S3, S4; PDC1, PDC3, PDC4, PDC6, PDC7 power relay S5. S7, S8, S9, S10. Total power output AC 1500W, DC 900W. Keep time 45min.
25.	Setting AC load 63804 CC mode, Setting PDC3, PDC4 63004 load, 10A, 15A.（Change the parameters according to the actual connection load）
26.	Monitor the voltage, current sample board and record channels current.
27.	Voltage module Channel 14, 15 AC voltage is 230VaC+/- 5Vac；DC channel 1, 3, 4, 6, 7 voltage is 24Vdc +/- 3Vdc.
28.	AC module Channel 2, 3, 4 AC current is 2.5A +/- 0.2A, 2A +/- 0.2, 1.5A +/- 0.2. DC module Channel 1, Channel 3, Channel 4, Channel 6, Channel 7 is 10A +/- 0.2A, 13A +/- 0.2A. 10A +/- 0.2A, 2.5A +/- 0.2A, 2A +/- 0.2A(Total 37.5A)
29.	Keep time 45min.
30.	Enable PAC1, PAC2 power relay S1, S2; PDC1, PDC3, PDC4, PDC6, PDC7 power relay S5. S7, S8, S9, S10. Total power output AC 2400W, DC 950W. Keep time 1min.
31.	Setting AC load 63804 CC mode, 8A, 2.5A current. Setting PDC3, PDC4 63004 load, 10A, 15A.（Change the parameters according to the actual connection load）
32.	Monitor the voltage, current sample board and record channels current.
33.	Voltage module Channel 14, 15 AC voltage is 230VaC+/- 5Vac；DC channel 1, 3, 4, 6, 7 voltage is 24Vdc +/- 3Vdc.
34.	AC module Channel 1 AC current is 8A +/- 0.2A, 2.5A +/- 0.2A. DC module Channel 1, Channel 3, Channel 4, Channel 6, Channel 7 is 10A +/- 0.2A, 15A +/- 0.2A. 10A +/- 0.2A, 2.5A +/- 0.2A, 2A +/- 0.2A(Total 39.5A)
35.	Keep time 1minutes.
36.	Enable relay module channel 5 contact (0.25s-5s) to set S2 system off.
37.	Disable AC source 61812 output, system off.
38.	Repeat 500 times.
Test passing conditions: 
1.	S2 system on status is normal.
2.	For AC 300W, DC 360W power load, PAC3 current is1.3A; PDC1, PDC2 current are 5A, 10A.
3.	For AC 1500W, DC 900W power load, PAC2, PAC3, PAC4 current are 2.5A, 2A, 1.5A; PDC1, PDC3, PDC4, PDC6, PDC7 are 10A, 13A, 10A, 2.5A, 2A.
4.	For AC 2400W, DC 950W power load, PAC1, PAC2 current is 8A, 2.5A; PDC1, PDC3, PDC4, PDC6, PDC7 are 10A, 15A, 10A, 2.5A, 1.5A
5.	During testing, no channel output fail. Outputs current is within the set range
