from max31855 import MAX31855, MAX31855Error
import numpy as np
import time

cs_pin_0 = 1 #IDSC IO01 Physical 28
clock_pin_0 = 0 #IDSD IO00 Physical 27

cs_pin_1 = 15 #RXD IO15 Physical 10 
clock_pin_1 = 14 #TXD IO14 Physical 8 

cs_pin_2 = 7 #CE1 IO07 Physical 26
clock_pin_2 = 8 #CE0 IO08 Physical 24

cs_pin_3 = 11 #SCLK IO11 Physical 23 good
clock_pin_3 = 9 #MISO IO09 Physical 21 good

cs_pin_4 = 10 #MOSI IO10 Physical 19 good
clock_pin_4 = 18 #IO18 IO18 Physical 11 good



units = "f"

window_length = 100

import os

def cls():
    os.system('cls' if os.name=='nt' else 'clear')

"""pins = [{'terminal':0,'sensor_code':'1_1','sensor_name':'L1 30','data_pin':26,'chip':None}
        ,{'terminal':1,'sensor_code':'1_2','sensor_name':'L1 50','data_pin':13,'chip':None}
        ,{'terminal':2,'sensor_code':'1_3','sensor_name':'L1 90','data_pin':21,'chip':None}
        ,{'terminal':3,'sensor_code':'1_4','sensor_name':'L1 180','data_pin':27,'chip':None}
        ,{'terminal':4,'sensor_code':'1_5','sensor_name':'L1 270','data_pin':4,'chip':None}
        ,{'terminal':5,'sensor_code':'1_6','sensor_name':'L1 320','data_pin':19,'chip':None}
        ,{'terminal':6,'sensor_code':'2_1','sensor_name':'L2 80','data_pin':20,'chip':None}
        ,{'terminal':7,'sensor_code':'2_2','sensor_name':'L2 150','data_pin':12,'chip':None}
        ,{'terminal':8,'sensor_code':'2_3','sensor_name':'L2 220','data_pin':22,'chip':None}
        ,{'terminal':9,'sensor_code':'2_4','sensor_name':'L2 300','data_pin':23,'chip':None}
        ,{'terminal':10,'sensor_code':'3_1','sensor_name':'L3 10','data_pin':16,'chip':None}
        ,{'terminal':11,'sensor_code':'3_2','sensor_name':'L3 90','data_pin':6,'chip':None}
        ,{'terminal':12,'sensor_code':'3_3','sensor_name':'L3 180','data_pin':5,'chip':None}
        ,{'terminal':13,'sensor_code':'3_4','sensor_name':'L3 270','data_pin':25,'chip':None}
        ,{'terminal':14,'sensor_code':'4_1','sensor_name':'L4 0','data_pin':24,'chip':None}
        #,{'terminal':15,'sensor_code':'0_1','sensor_name':'Firebox','data_pin':17,'chip':None}
        ]
"""

pins = [26,13,21,27,4,19,20,12,22,23,16,6,5,25,24]
labels = ['1_1','1_2','1_3','1_4','1_5','1_6','2_1','2_2','2_3','2_4','3_1','3_2','3_3','3_4','4_1']


print(pins[0:4])
print(pins[4:8])
print(pins[8:14])

chips = []

#for i, pin in enumerate(pins):
#    chips.append(MAX31855(cs_pin_4,clock_pin_4,pin,units))

for i, pin in enumerate(pins):
    if i < 4:
        chips.append(MAX31855(cs_pin_0,clock_pin_0,pin,units))
    elif i < 8:
        chips.append(MAX31855(cs_pin_1,clock_pin_1,pin,units))
    elif i < 16:
        chips.append(MAX31855(cs_pin_2,clock_pin_2,pin,units))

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
    
    while True:
        print('-'*50)
        for i,chip in enumerate(chips): 
            try:
                temp = chip.get()
            except MAX31855Error as ME:
                temp = str(ME)

            try:
                cold = chip.get_rj()
            except MAX31855Error as ME:
                cold = str(ME)

            try:
                nist = chip.get_NIST()
            except MAX31855Error as ME:
                nist = str(ME)

            temp_holder_list[i]['temperature_array'].pop(0)
            temp_holder_list[i]['temperature_array'].append(temp)
            if isinstance(temp,float):
                if temp > 32.0 and temp > temp_holder_list[i]['maximum_temperature']:
                    temp_holder_list[i]['maximum_temperature'] = temp
                if temp > 32.0 and temp < temp_holder_list[i]['minimum_temperature']:
                    temp_holder_list[i]['minimum_temperature'] = temp
            temp_holder_list[i]['current_reading'] = str(temp)

            nums_val = list(tmp for tmp in temp_holder_list[i]['temperature_array'] if isinstance(tmp,float))
            #print(nums_val)
            nums = list(tmp for tmp in nums_val if tmp > 32.0)
            
            #print(nums)

            #only accept up to 5 errors

            if window_length - len(nums) <= 90:
                med_temp = str(np.median(nums))
            else:
                med_temp = '---'

            print(labels[i] + "|" + str(pins[i]) + ': ' + str(med_temp) + "|" +  str(temp_holder_list[i]['minimum_temperature']) + \
                      "|" +  str(temp_holder_list[i]['maximum_temperature']) + "|" +  temp_holder_list[i]['current_reading'] + \
                        "|" + str(cold) + "|" + str(nist))
        print('-'*50)
        #time.sleep(.1)
        cls()
        


if __name__ == '__main__':
    run()