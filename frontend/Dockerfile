FROM node:22-alpine

WORKDIR /app

# Copiar los archivos de configuración de dependencias
COPY package*.json ./

# Instalar las dependencias de Node
RUN npm install

# Copiar el resto del código del frontend
COPY . .

# Exponer el puerto por defecto de Vite
EXPOSE 5173

# Ejecutar Vite exponiendo el host para que sea accesible desde fuera del contenedor
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--port", "5173"]
