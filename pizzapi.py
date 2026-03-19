#!/usr/bin/python3.9

from paho.mqtt import client as mqtt_client
import random
import time
import sys
import smbus2
import bme280
import numpy as np

import paho.mqtt.client as mqtt
from max6675 import MAX6675, MAX6675Error
from max31855 import MAX31855, MAX31855Error
import datetime
import json


broker = '192.168.1.150'
port = 1883
topic = 'pizzapi/test'
client_id = f'python-mqtt-{random.randint(0,1000)}'
username = MQTT_USER_NAME
password = MQTT_PASSWORD

cs_pin_0 = 1 #IDSC IO01 Physical 28
clock_pin_0 = 0 #IDSD IO00 Physical 27

cs_pin_1 = 15 #RXD IO15 Physical 10 
clock_pin_1 = 14 #TXD IO14 Physical 8 

cs_pin_2 = 7 #CE1 IO07 Physical 26
clock_pin_2 = 8 #CE0 IO08 Physical 24

#cs_pin_3 = 11 #SCLK IO11 Physical 23 good
#clock_pin_3 = 9 #MISO IO09 Physical 21 good

#cs_pin_4 = 10 #MOSI IO10 Physical 19 good
#clock_pin_4 = 18 #IO18 IO18 Physical 11 good

units = "f"

port_bme = 1
address_0 = 0x76
address_1 = 0x77
bus = smbus2.SMBus(port_bme)

report_seconds = 5
window_length = 100

calibration_params_0 = bme280.load_calibration_params(bus, address_0)
calibration_params_1 = bme280.load_calibration_params(bus, address_1)

pins = [{'terminal':0,'sensor_code':'L1_1','sensor_name':'L1 30','data_pin':26,'chip':None}
        ,{'terminal':1,'sensor_code':'L1_2','sensor_name':'L1 50','data_pin':13,'chip':None}
        ,{'terminal':2,'sensor_code':'L1_3','sensor_name':'L1 90','data_pin':21,'chip':None}
        ,{'terminal':3,'sensor_code':'L1_4','sensor_name':'L1 180','data_pin':27,'chip':None}
        ,{'terminal':4,'sensor_code':'L1_5','sensor_name':'L1 270','data_pin':4,'chip':None}
        ,{'terminal':5,'sensor_code':'L1_6','sensor_name':'L1 320','data_pin':19,'chip':None}
        ,{'terminal':6,'sensor_code':'L2_1','sensor_name':'L2 80','data_pin':20,'chip':None}
        ,{'terminal':7,'sensor_code':'L2_2','sensor_name':'L2 150','data_pin':12,'chip':None}
        ,{'terminal':8,'sensor_code':'L2_3','sensor_name':'L2 220','data_pin':22,'chip':None}
        ,{'terminal':9,'sensor_code':'L2_4','sensor_name':'L2 300','data_pin':23,'chip':None}
        ,{'terminal':10,'sensor_code':'L3_1','sensor_name':'L3 10','data_pin':16,'chip':None}
        ,{'terminal':11,'sensor_code':'L3_2','sensor_name':'L3 90','data_pin':6,'chip':None}
        ,{'terminal':12,'sensor_code':'L3_3','sensor_name':'L3 180','data_pin':5,'chip':None}
        ,{'terminal':13,'sensor_code':'L3_4','sensor_name':'L3 270','data_pin':25,'chip':None}
        ,{'terminal':14,'sensor_code':'L4_1','sensor_name':'L4 0','data_pin':24,'chip':None}
        #,{'terminal':15,'sensor_code':'0_1','sensor_name':'Firebox','data_pin':18,'chip':None}
        ]

#for sensor in pins:
#    sensor['chip'] = MAX31855(cs_pin,clock_pin,sensor['data_pin'],units)


for i, sensor in enumerate(pins):
    if i < 4:
        sensor['chip'] = (MAX31855(cs_pin_0,clock_pin_0,sensor['data_pin'],units))
    elif i < 8:
        sensor['chip'] = (MAX31855(cs_pin_1,clock_pin_1,sensor['data_pin'],units))
    elif i < 16:
        sensor['chip'] = (MAX31855(cs_pin_2,clock_pin_2,sensor['data_pin'],units))


# The callback for when the client receives a CONNACK response from the server.
def on_connect(client, userdata, flags, reason_code, properties):
    print(f"Connected with result code {reason_code}")
    # Subscribing in on_connect() means that if we lose the connection and
    # reconnect then subscriptions will be renewed.
    client.subscribe("$SYS/#")

# The callback for when a PUBLISH message is received from the server.
def on_message(client, userdata, msg):
    print(msg.topic+" "+str(msg.payload))

mqttc = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
mqttc.username_pw_set(username, password)
mqttc.on_connect = on_connect
mqttc.on_message = on_message

mqttc.connect(broker, port, 60)

# Blocking call that processes network traffic, dispatches callbacks and
# handles reconnecting.
# Other loop*() functions are available that give a threaded interface and a
# manual interface.


def run():
    #initialize temperature holding arrays
    temp_holder_list = []
    #number of sensors
    for j in range(0,len(pins)):
        temp_holder = []
        #number of slots in window
        for i in range(0,window_length):
            temp_holder.append('---')
        temp_data = {'temperature_array':temp_holder,'minimum_temperature':1000,'maximum_temperature':32.0,'current_reading':''}
        temp_holder_list.append(temp_data)
    #initialize band and total holders
    band_1_temperature = []
    band_2_temperature = []
    band_3_temperature = []
    band_4_temperature = []

    for i in range(0,10):
        band_1_temperature.append('---')
        band_2_temperature.append('---')
        band_3_temperature.append('---')
        band_4_temperature.append('---')
    dome_temperature = band_1_temperature + band_2_temperature + band_3_temperature + band_4_temperature

    #initialize timer
    start_time = datetime.datetime.now()

    while True:
        #mqttc.loop_start()
        #mqttc.publish(topic,'pizzapi test')

        for i,sensor in enumerate(pins):
            #loop through sensors
            temp = '---'
            #read temperatures
            try:
                temp = sensor['chip'].get()
            except MAX31855Error as ME:
                temp = str(ME)
            #time.sleep(.1)
            #slide temp window to new measure last window_length measures
            temp_holder_list[i]['temperature_array'].pop(0)
            temp_holder_list[i]['temperature_array'].append(temp)
            if isinstance(temp,float):
                if temp > temp_holder_list[i]['maximum_temperature']:
                    temp_holder_list[i]['maximum_temperature'] = temp
                if temp < temp_holder_list[i]['minimum_temperature']:
                    temp_holder_list[i]['minimum_temperature'] = temp
            temp_holder_list[i]['current_reading'] = str(temp)

        #update timer   
        current_time =  datetime.datetime.now()
        elapsed_time = current_time - start_time

        #Report once timer runs out
        if elapsed_time.seconds >= report_seconds:
            data_0 = bme280.sample(bus, address_0, calibration_params_0)
            data_1 = bme280.sample(bus, address_1, calibration_params_1)

            #print(data_0)
            #print(data_1)

            amb_data = {'timestamp':str(data_0.timestamp),
                        'temperature':data_0.temperature * 9.0/5.0 + 32 ,
                        'pressure':data_0.pressure,
                        'humidity':data_0.humidity,}

            attic_data = {'timestamp':str(data_1.timestamp),
                        'temperature':data_1.temperature * 9.0/5.0 + 32,
                        'pressure':data_1.pressure,
                        'humidity':data_1.humidity,}

            dome_data = {}
            #print('-'*50)
            for i, sensor in enumerate(pins):        

                nums_val = list(tmp for tmp in temp_holder_list[i]['temperature_array'] if isinstance(tmp,float))
                nums = list(tmp for tmp in nums_val if tmp > 32.0)
                #only accept up to 5 errors

                #print(nums)

                if window_length - len(nums) <= 90:
                    med_temp = str(np.median(nums))
                else:
                    med_temp = '---'

                dome_data[sensor['sensor_code']] = {'name':sensor['sensor_name'],'temperature':med_temp}

                
                #print(str(sensor['terminal']) + ': ' + str(med_temp) + "|" +  str(temp_holder_list[i]['minimum_temperature']) + \
                #      "|" +  str(temp_holder_list[i]['maximum_temperature']) + "|" +  temp_holder_list[i]['current_reading'])
                
                #json.dumps()
            
            #reset timer
            msg = {'ambient_sensor':amb_data,'attic_sensor':attic_data,'dome_sensors':dome_data}

            #print(json.dumps(msg))
            mqttc.publish(topic,json.dumps(msg))
            start_time = datetime.datetime.now()


        #temp_0 = str(pins[0]['chip'].get())
        #temp_1 = str(pins[1]['chip'].get())
        #print(temp_0,temp_1)
        #mqttc.publish(topic,'temp_0:' + str(temp_0) + ', temp_1:' + str(temp_1))
        #mqttc.loop_stop()
        #time.sleep(.25)
        """while True:
            mqttc.loop_forever()
            temp_0 = str(max.get())
            print(temp_0)
            mqttc.publish(topic,temp_0)
            time.sleep(2)"""


if __name__ == '__main__':
    run()