#include <Arduino.h>
#include "driver/rtc_io.h"

// Pinos da UART2 para o módulo E32
#define RX_PIN 18 // TXD do E32
#define TX_PIN 19 // RXD do E32

// Pinos de controle de modo e status do E32
#define M0_PIN  25
#define M1_PIN  26
#define AUX_PIN 27

// Pinos analógicos dos sensores
#define SENSOR_PIN 34 
#define BATERIA_PIN 33 // Sensor de tensão

// Configuração do intervalo de sono (ex: 15 minutos)
#define TEMPO_SONO_MINUTOS 15
#define uS_TO_S_FACTOR 1000000ULL

// Configuração do destino na Central (Raspberry Pi): Endereço 0x0000, Canal 23
const uint8_t DEST_ADDH = 0x00;
const uint8_t DEST_ADDL = 0x00;
const uint8_t DEST_CHAN = 0x17; 

// ID exclusivo deste sensor físico para o banco de dados
const int ID_SENSOR = 10;

HardwareSerial LoRaSerial(2);

// Função para aguardar o E32 processar operações
void aguardarAUX() {
  unsigned long timeout = millis();
  while (digitalRead(AUX_PIN) == LOW) {
    if (millis() - timeout > 1000) {
      Serial.println("[Aviso] Timeout aguardando liberacao do pino AUX.");
      break;
    }
    delay(1);
  }
}

// Acorda o módulo E32 para o Modo 0 (Normal)
void acordarE32() {
  rtc_gpio_hold_dis((gpio_num_t)M0_PIN);
  rtc_gpio_hold_dis((gpio_num_t)M1_PIN);

  digitalWrite(M0_PIN, LOW);
  digitalWrite(M1_PIN, LOW);
  delay(10);
  aguardarAUX();

  delay(100);
}

// Coloca o módulo E32 no Modo 3 (Sleep) e trava os pinos no RTC
void dormirE32() {
  digitalWrite(M0_PIN, HIGH);
  digitalWrite(M1_PIN, HIGH);
  delay(10);
  aguardarAUX();

  rtc_gpio_init((gpio_num_t)M0_PIN);
  rtc_gpio_set_direction((gpio_num_t)M0_PIN, RTC_GPIO_MODE_OUTPUT_ONLY);
  rtc_gpio_set_level((gpio_num_t)M0_PIN, 1);
  rtc_gpio_hold_en((gpio_num_t)M0_PIN);

  rtc_gpio_init((gpio_num_t)M1_PIN);
  rtc_gpio_set_direction((gpio_num_t)M1_PIN, RTC_GPIO_MODE_OUTPUT_ONLY);
  rtc_gpio_set_level((gpio_num_t)M1_PIN, 1);
  rtc_gpio_hold_en((gpio_num_t)M1_PIN);
}

// Função de leitura analógica bruta com média móvel para Umidade
int lerUmidadeBruta() {
  const int leituras = 10;
  long soma = 0;

  for (int i = 0; i < leituras; i++) {
    soma += analogRead(SENSOR_PIN);
    delay(20);
  }

  return soma / leituras;
}

// Função de leitura da tensão da bateria calibrada
float lerVoltagemBateria() {
  const int leituras = 10;
  long soma = 0;
  
  for (int i = 0; i < leituras; i++) {
    soma += analogRead(BATERIA_PIN);
    delay(20);
  }
  
  float mediaADC = soma / (float)leituras;
  float tensaoPino = (mediaADC / 4095.0) * 3.3;
  
  // Multiplicador 6.16 calibrado via multímetro (3.40V real / 2.76V lido)
  float tensaoBateria = tensaoPino * 6.16; 
  
  return tensaoBateria;
}

void setup() {
  Serial.begin(115200);
  
  pinMode(M0_PIN, OUTPUT);
  pinMode(M1_PIN, OUTPUT);
  pinMode(AUX_PIN, INPUT);
  
  pinMode(SENSOR_PIN, INPUT);
  pinMode(BATERIA_PIN, INPUT); 

  acordarE32();
  LoRaSerial.begin(9600, SERIAL_8N1, RX_PIN, TX_PIN);

  Serial.println("\n==========================================");
  Serial.println("  ESP32 ACORDOU - TELEMETRIA GHYDRO       ");
  Serial.println("==========================================");

  int valorBruto = lerUmidadeBruta();
  float voltagemBat = lerVoltagemBateria();

  // JSON contendo apenas os dados puros para processamento no backend
  String payload = "{\"sensor_id\": " + String(ID_SENSOR) + ", \"valor_bruto\": " + String(valorBruto) + ", \"tensao_bateria\": " + String(voltagemBat, 2) + "}";

  LoRaSerial.write(DEST_ADDH);
  LoRaSerial.write(DEST_ADDL);
  LoRaSerial.write(DEST_CHAN);
  LoRaSerial.println(payload);
  LoRaSerial.flush(); 

  aguardarAUX();
  
  Serial.printf("[Sensor] Bruto: %d | Bateria: %.2fV | Pacote: %s\n", valorBruto, voltagemBat, payload.c_str());
  Serial.println("[Sistema] Colocando E32 e ESP32 em sono profundo...");

  delay(2000);

  dormirE32();

  esp_sleep_enable_timer_wakeup(TEMPO_SONO_MINUTOS * 60ULL * uS_TO_S_FACTOR);
  //esp_sleep_enable_timer_wakeup(TEMPO_SONO_MINUTOS * uS_TO_S_FACTOR);
  esp_deep_sleep_start();
}

void loop() {
}