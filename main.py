from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import psycopg2
from psycopg2 import OperationalError
from datetime import datetime
import sqlite3
import threading
import time

app = FastAPI(title="API GHydro - Telemetria de Solo")

# =====================================================================
# CONFIGURAÇÕES
# =====================================================================
DB_CONFIG = {
    "host": "",
    "port": ,
    "user": "",
    "password": "",
    "database": ""
}

LOCAL_DB = "local_ghydro.db"

class LeituraSensorDTO(BaseModel):
    sensor_id: int
    valor_bruto: int
    tensao_bateria: float

# =====================================================================
# BANCO LOCAL (SQLITE) - OFFLINE BUFFER
# =====================================================================
def inicializar_banco_local():
    """Cria a tabela local caso ela não exista."""
    conn = sqlite3.connect(LOCAL_DB)
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS leituras_pendentes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sensor_id INTEGER,
            timestamp TEXT,
            valor_bruto INTEGER,
            valor_tratado REAL,
            unidade_medida TEXT,
            bateria_porcentagem REAL
        )
    ''')
    conn.commit()
    conn.close()

def salvar_localmente(sensor_id, timestamp, valor_bruto, valor_tratado, unidade_medida, bat_porcentagem):
    """Salva os dados no banco SQLite local quando o Postgres está offline."""
    try:
        conn = sqlite3.connect(LOCAL_DB)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO leituras_pendentes (sensor_id, timestamp, valor_bruto, valor_tratado, unidade_medida, bateria_porcentagem)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (sensor_id, str(timestamp), valor_bruto, valor_tratado, unidade_medida, bat_porcentagem))
        conn.commit()
        conn.close()
        print(f"[Buffer Local] Postgres offline. Dados do sensor {sensor_id} salvos em {LOCAL_DB}.")
    except Exception as e:
        print(f"[Erro Crítico] Falha ao salvar no banco local: {e}")

# =====================================================================
# SINCRONIZAÇÃO EM SEGUNDO PLANO
# =====================================================================
def tentar_sincronizar_buffer():
    """Roda em segundo plano tentando enviar dados represados para a nuvem."""
    while True:
        time.sleep(60) # Tenta sincronizar a cada 1 minuto
        try:
            conn_sqlite = sqlite3.connect(LOCAL_DB)
            cursor_sqlite = conn_sqlite.cursor()
            cursor_sqlite.execute('SELECT * FROM leituras_pendentes')
            registros = cursor_sqlite.fetchall()
            
            if registros:
                # Se há registros, tenta conectar no Postgres
                conn_pg = psycopg2.connect(**DB_CONFIG)
                cursor_pg = conn_pg.cursor()
                
                query = """
                    INSERT INTO "leitura_sensor" 
                    (sensor_id, timestamp, "valor_bruto", "valor_tratado", "unidade_medida", bateria_porcentagem) 
                    VALUES (%s, %s, %s, %s, %s, %s);
                """
                
                sucesso_ids = []
                for reg in registros:
                    id_local, s_id, t_stamp, v_bruto, v_tratado, u_medida, bat_pct = reg
                    # Converte a string de data de volta para objeto datetime
                    ts_obj = datetime.fromisoformat(t_stamp) if isinstance(t_stamp, str) else t_stamp
                    
                    cursor_pg.execute(query, (s_id, ts_obj, v_bruto, v_tratado, u_medida, bat_pct))
                    sucesso_ids.append(id_local)
                
                conn_pg.commit()
                cursor_pg.close()
                conn_pg.close()
                
                # Após inserir no Postgres com sucesso, apaga do SQLite
                for id_apagar in sucesso_ids:
                    cursor_sqlite.execute('DELETE FROM leituras_pendentes WHERE id = ?', (id_apagar,))
                conn_sqlite.commit()
                
                print(f"[Sincronização] {len(sucesso_ids)} leituras antigas enviadas com sucesso para a nuvem.")
                
            conn_sqlite.close()
        except OperationalError:
            # Postgres continua offline, tenta novamente no próximo ciclo
            pass
        except Exception as e:
            print(f"[Erro Sincronização] Falha durante sincronização do buffer: {e}")

@app.on_event("startup")
def iniciar_servicos():
    inicializar_banco_local()
    # Inicia a thread que vai esvaziar o buffer silenciosamente em segundo plano
    threading.Thread(target=tentar_sincronizar_buffer, daemon=True).start()
    print("[API] Banco local verificado e serviço de sincronização iniciado.")

# =====================================================================
# ROTAS DA API
# =====================================================================
def salvar_no_banco(sensor_id: int, valor_bruto: int, valor_tratado: float, bat_porcentagem: float):
    conexao = None
    cursor = None
    agora = datetime.now()
    unidade_medida = "PORCENTAGEM"
    
    try:
        # Tenta conexão direta com a nuvem (PostgreSQL)
        conexao = psycopg2.connect(**DB_CONFIG)
        cursor = conexao.cursor()
        
        query = """
            INSERT INTO "leitura_sensor" 
            (sensor_id, timestamp, "valor_bruto", "valor_tratado", "unidade_medida", bateria_porcentagem) 
            VALUES (%s, %s, %s, %s, %s, %s);
        """
        
        cursor.execute(query, (sensor_id, agora, valor_bruto, valor_tratado, unidade_medida, bat_porcentagem))
        conexao.commit()
        print(f"[Sucesso] Leitura salva diretamente na nuvem para o Sensor {sensor_id}.")
        return True
        
    except OperationalError:
        # Se cair aqui, a nuvem está fora do ar. Salva no SQLite e responde sucesso para o Gateway.
        salvar_localmente(sensor_id, agora, valor_bruto, valor_tratado, unidade_medida, bat_porcentagem)
        return True
        
    except Exception as e:
        print(f"[Erro SQL] Falha grave de integridade de dados: {e}")
        if conexao:
            conexao.rollback()
        return False
    finally:
        if cursor: cursor.close()
        if conexao: conexao.close()

@app.post("/umidade")
async def receber_umidade(dados: LeituraSensorDTO):
    # Calibração da Umidade
    VALOR_SECO = 2630
    VALOR_MOLHADO = 1775
    
    if dados.valor_bruto >= VALOR_SECO:
        valor_tratado = 0.0
    elif dados.valor_bruto <= VALOR_MOLHADO:
        valor_tratado = 100.0
    else:
        valor_tratado = ((VALOR_SECO - dados.valor_bruto) / (VALOR_SECO - VALOR_MOLHADO)) * 100.0

    # Calibração da Bateria
    curva_bateria = [
        (4.20, 100.0),
        (4.10, 90.0),
        (4.00, 80.0),
        (3.90, 70.0),
        (3.85, 60.0),
        (3.80, 50.0),
        (3.75, 40.0),
        (3.70, 25.0),
        (3.60, 15.0),
        (3.40, 5.0),
        (3.20, 0.0)
    ]

    v = dados.tensao_bateria
    if v >= curva_bateria[0][0]:
        bat_porcentagem = 100.0
    elif v <= curva_bateria[-1][0]:
        bat_porcentagem = 0.0
    else:
        for i in range(len(curva_bateria) - 1):
            v_alto, p_alto = curva_bateria[i]
            v_baixo, p_baixo = curva_bateria[i + 1]
            if v_baixo <= v <= v_alto:
                bat_porcentagem = p_baixo + ((v - v_baixo) / (v_alto - v_baixo)) * (p_alto - p_baixo)
                break

    # Persistência de Dados (Com redundância offline)
    sucesso = salvar_no_banco(
        sensor_id=dados.sensor_id, 
        valor_bruto=dados.valor_bruto, 
        valor_tratado=valor_tratado, 
        bat_porcentagem=bat_porcentagem
    )
    
    if sucesso:
        return {"status": "sucesso", "mensagem": "Dados processados (na nuvem ou em buffer)"}
    else:
        raise HTTPException(status_code=500, detail="Falha na gravação dos dados")

@app.get("/")
def rota_inicial():
    return {"status": "online", "projeto": "GHydro API"}